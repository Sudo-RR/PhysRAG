"""Baseline A: grep and read (SPECIFICATION §10.2).

What an agent can do with text search over a checkout, made deterministic:

1. **Terms.** The query is case-folded and split into words (runs of letters, digits,
   ``_`` and ``'``) and single non-ASCII symbols such as ``∑``. English stop words and
   one-character ASCII terms are dropped, so a one-letter symbol such as the reals'
   double-struck R stays. At most 16 terms are kept.
2. **Grep.** Every Lean file under the source's roots, at a pinned commit, is searched for
   each term as a fixed string, ignoring case by Unicode case folding.
3. **Read.** Each file with a match is divided into declarations. A declaration runs from
   its doc comment, or its header line, to the start of the next declaration. Names are
   qualified with the enclosing ``namespace`` blocks.
4. **Rank.** Declarations with a match are ordered by the number of distinct terms in them,
   then the number of terms in their name, then the number of matches, then by source,
   path and line. The first ``k`` are the result.

Files are read from Git objects and never checked out. Nothing is elaborated, so names
made by macros or ``variable`` binders are invisible here. Local Lean lookup, the rest of
baseline A, waits for the isolated builders of Stage 2. The run's digest covers its inputs
and ranked results, so a re-run on the same commits must reproduce it exactly.
"""

from __future__ import annotations

import bisect
import heapq
import platform
import re
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import accumulate, chain
from typing import Final

from physrag.benchmark.common import canonical_json, clean, digest, root_module
from physrag.benchmark.queries import Query, QuerySet
from physrag.registry.models import Source
from physrag.resolve.git import CachedRepository, RemoteCache, TreeFile

BASELINE: Final = {"id": "A", "name": "grep-and-read", "version": 1}
REPORT_SCHEMA_VERSION: Final = 1
DEFAULT_K: Final = 20
MAX_TERMS: Final = 16
MAX_FILE_BYTES: Final = 4 * 1024 * 1024
MAX_SOURCE_BYTES: Final = 1024 * 1024 * 1024
_READ_BATCH_BYTES: Final = 64 * 1024 * 1024
_REGULAR_FILE_MODES: Final = frozenset({"100644", "100755"})
_STOP_WORD_TEXT: Final = (
    "a an and any are as at be by for from has have how if in into is it its of on or "
    "that the their there these this those to under was what when where which with"
)
STOP_WORDS: Final = frozenset(_STOP_WORD_TEXT.split())
# Words, and each non-ASCII symbol on its own: ∑, →, ⟪.
_TERM: Final = re.compile(r"[\w']+|[^\s\w\x00-\x7f]")
_HEADER: Final = re.compile(
    r"\s*(?:@\[[^\]]*\]\s*)*"
    r"(?:(?:private|protected|noncomputable|partial|unsafe|nonrec|scoped|local)\s+)*"
    r"(?P<kind>class inductive|theorem|lemma|def|abbrev|instance|structure|class|inductive"
    r"|axiom|opaque)\b(?:[ \t]+(?P<name>[^\s:({\[⦃]+))?"
)
_NAMESPACE: Final = re.compile(r"namespace\s+(\S+)")
_OPENS_SCOPE: Final = re.compile(r"(?:noncomputable\s+)?section\b|mutual\b")
_END: Final = re.compile(r"end\b")
_ATTRIBUTES_ONLY: Final = re.compile(r"\s*(?:@\[[^\]]*\]\s*)+")
_COMMENT_TOKEN: Final = re.compile(r"/-|-/|--")


class BaselineError(Exception):
    """The baseline cannot run as asked."""


@dataclass(frozen=True, slots=True)
class Declaration:
    start: int
    """First line of the declaration's text, its doc comment if it has one, from 0."""
    line: int
    """Its header line, from 1."""
    kind: str
    name: str


def terms(text: str) -> list[str]:
    """The query's search terms, in order of first appearance."""
    found: list[str] = []
    for word in _TERM.findall(text.casefold()):
        term = word.strip("'")
        too_short = len(term) < 2 and term.isascii()
        if not too_short and term not in STOP_WORDS and term not in found:
            found.append(term)
    return found[:MAX_TERMS]


def _scan_comments(line: str, depth: int) -> tuple[int, bool]:
    """Block-comment depth after the line, and whether a doc comment opened outside any
    comment on it. Lean block comments nest; ``--`` outside one ends the line."""
    opened_doc = False
    for token in _COMMENT_TOKEN.finditer(line):
        text = token.group()
        if text == "--" and depth == 0:
            break
        if text == "/-":
            if depth == 0 and line[token.end() : token.end() + 1] == "-":
                opened_doc = True
            depth += 1
        elif text == "-/" and depth > 0:
            depth -= 1
    return depth, opened_doc


def declarations(text: str) -> list[Declaration]:
    """The declarations a reader finds in a Lean file, without elaborating it."""
    found: list[Declaration] = []
    scopes: list[str | None] = []
    depth = 0
    doc_start: int | None = None
    for index, line in enumerate(text.split("\n")):
        if depth == 0:
            stripped = line.strip()
            header = _HEADER.match(line)
            if header:
                name = (header["name"] or "").rstrip(".")
                prefix = ".".join(scope for scope in scopes if scope)
                if name.startswith("_root_."):
                    name = name.removeprefix("_root_.")
                elif name and prefix:
                    name = f"{prefix}.{name}"
                start = index if doc_start is None else doc_start
                found.append(Declaration(start, index + 1, header["kind"], clean(name, 1000)))
                doc_start = None
            elif namespace := _NAMESPACE.match(stripped):
                scopes.append(namespace[1])
                doc_start = None
            elif _OPENS_SCOPE.match(stripped):
                scopes.append(None)
                doc_start = None
            elif _END.match(stripped):
                if scopes:
                    scopes.pop()
                doc_start = None
            elif (
                stripped and not _ATTRIBUTES_ONLY.fullmatch(line) and not stripped.startswith("/-")
            ):
                doc_start = None
        if "/-" in line or "-/" in line:
            depth, opened_doc = _scan_comments(line, depth)
            if opened_doc:
                doc_start = index
    return found


@dataclass(slots=True)
class _File:
    path: str
    text: bytes
    """Case-folded and UTF-8 encoded: a byte holds an ASCII character, where a string of
    mathematical text would spend up to four."""
    declarations: list[Declaration]
    starts: list[int]
    """Byte offset in ``text`` where each declaration's text starts."""
    folded_names: list[str]


def _index_file(path: str, text: str) -> _File:
    found = declarations(text)
    # Case folding never adds or removes a line break, so the line structure survives.
    folded = text.casefold().encode()
    line_starts = list(accumulate((len(line) + 1 for line in folded.split(b"\n")), initial=0))
    return _File(
        path=path,
        text=folded,
        declarations=found,
        starts=[line_starts[declaration.start] for declaration in found],
        folded_names=[declaration.name.casefold() for declaration in found],
    )


@dataclass(frozen=True, slots=True)
class Hit:
    source: str
    path: str
    line: int
    kind: str
    name: str
    terms: int
    in_name: int
    matches: int

    def to_json(self, rank: int) -> dict[str, object]:
        return {
            "rank": rank,
            "source": self.source,
            "path": self.path,
            "line": self.line,
            "kind": self.kind,
            "name": self.name,
            "terms": self.terms,
            "in_name": self.in_name,
            "matches": self.matches,
        }


type _Ranked = tuple[int, int, int, int, str, int, Hit]


def _rank_key(entry: _Ranked) -> tuple[int, int, int, int, str, int]:
    return entry[:6]


def _search_file(
    file: _File, query_terms: Sequence[str], source: str, source_index: int
) -> list[_Ranked]:
    found: dict[int, tuple[set[str], int]] = {}
    for term in query_terms:
        # UTF-8 is self-synchronising: a byte match is a character match.
        encoded = term.encode()
        position = file.text.find(encoded)
        while position != -1:
            index = bisect.bisect_right(file.starts, position) - 1
            if index >= 0:
                seen, count = found.get(index, (set(), 0))
                seen.add(term)
                found[index] = (seen, count + 1)
            position = file.text.find(encoded, position + len(encoded))
    ranked: list[_Ranked] = []
    for index, (seen, count) in found.items():
        declaration = file.declarations[index]
        in_name = sum(term in file.folded_names[index] for term in query_terms)
        hit = Hit(
            source,
            file.path,
            declaration.line,
            declaration.kind,
            declaration.name,
            len(seen),
            in_name,
            count,
        )
        ranked.append((-len(seen), -in_name, -count, source_index, file.path, hit.line, hit))
    return ranked


@dataclass(slots=True)
class _Corpus:
    source: Source
    commit: str
    tree: str
    files: list[_File] = field(default_factory=list)
    bytes: int = 0
    declarations: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)

    def to_json(self) -> dict[str, object]:
        return {
            "source": self.source.id,
            "url": self.source.url,
            "commit": self.commit,
            "tree": self.tree,
            "roots": [root.module for root in self.source.roots],
            "files": len(self.files),
            "bytes": self.bytes,
            "declarations": self.declarations,
            "skipped": [{"path": path, "reason": reason} for path, reason in self.skipped],
        }


def _batches(entries: Sequence[TreeFile]) -> Iterator[list[TreeFile]]:
    batch: list[TreeFile] = []
    size = 0
    for entry in entries:
        if batch and size + (entry.size or 0) > _READ_BATCH_BYTES:
            yield batch
            batch, size = [], 0
        batch.append(entry)
        size += entry.size or 0
    if batch:
        yield batch


def _load(
    source: Source,
    repository: CachedRepository,
    commit: str,
    *,
    max_file_bytes: int,
    max_source_bytes: int,
) -> _Corpus:
    corpus = _Corpus(source, commit, repository.tree(commit))
    wanted: list[TreeFile] = []
    for entry in repository.list_files(commit):
        if root_module(source, entry.path) is None:
            continue
        reason = None
        if entry.kind != "blob" or entry.mode not in _REGULAR_FILE_MODES:
            reason = "not a regular file; links are never followed"
        elif not entry.path.isprintable():
            reason = "its path has unprintable characters"
        elif entry.size is None or entry.size > max_file_bytes:
            reason = f"larger than {max_file_bytes} bytes"
        if reason is None:
            wanted.append(entry)
        else:
            corpus.skipped.append((clean(entry.path, 300), reason))
    total = sum(entry.size or 0 for entry in wanted)
    if total > max_source_bytes:
        raise BaselineError(
            f"{source.id}: {total} bytes of Lean files under the roots; the limit is "
            f"{max_source_bytes}"
        )
    for batch in _batches(wanted):
        objects = repository.read_objects([entry.object_id for entry in batch])
        for entry in batch:
            data = objects[entry.object_id][1]
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                corpus.skipped.append((clean(entry.path, 300), "not valid UTF-8"))
                continue
            indexed = _index_file(entry.path, text)
            corpus.files.append(indexed)
            corpus.bytes += len(data)
            corpus.declarations += len(indexed.declarations)
    return corpus


def run_baseline_a(
    query_set: QuerySet,
    sources: Sequence[Source],
    cache: RemoteCache,
    *,
    commits: Mapping[str, str] | None = None,
    k: int = DEFAULT_K,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_source_bytes: int = MAX_SOURCE_BYTES,
) -> dict[str, object]:
    """Run baseline A over the sources and return its report. ``cache`` must hold full
    objects (``RemoteCache(..., partial=False)``). ``commits`` pins a source to a commit or
    ref instead of its tracked ref. One source is held in memory at a time."""
    if not 1 <= k <= 1000:
        raise BaselineError("k must be between 1 and 1000")
    commits = commits or {}
    known = {source.id for source in sources}
    unknown = sorted(set(commits) - known)
    if unknown:
        raise BaselineError(f"pins name sources that are not searched: {unknown}")

    query_terms = {query.id: terms(query.text) for query in query_set.queries}
    best: dict[str, list[_Ranked]] = {query.id: [] for query in query_set.queries}
    corpora: list[dict[str, object]] = []
    load_seconds = search_seconds = 0.0
    for source_index, source in enumerate(sources):
        started = time.perf_counter()
        repository = cache.repository(source.url)
        commit = repository.resolve_ref(commits.get(source.id, source.ref))
        corpus = _load(
            source,
            repository,
            commit,
            max_file_bytes=max_file_bytes,
            max_source_bytes=max_source_bytes,
        )
        corpora.append(corpus.to_json())
        load_seconds += time.perf_counter() - started
        started = time.perf_counter()
        for query in query_set.queries:
            if not _searches(query, source):
                continue
            ranked = (
                entry
                for file in corpus.files
                for entry in _search_file(file, query_terms[query.id], source.id, source_index)
            )
            # The key is a total order, so keeping the best k per source loses nothing.
            best[query.id] = heapq.nsmallest(k, chain(best[query.id], ranked), key=_rank_key)
        search_seconds += time.perf_counter() - started
        del corpus

    core: dict[str, object] = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "kind": "baseline-run",
        "baseline": dict(BASELINE),
        "parameters": {
            "k": k,
            "max_terms": MAX_TERMS,
            "max_file_bytes": max_file_bytes,
            "stop_words": sorted(STOP_WORDS),
        },
        "queries": {
            "id": query_set.id,
            "purpose": query_set.purpose,
            "split": query_set.split,
            "digest": query_set.digest,
            "count": len(query_set.queries),
        },
        "corpus": corpora,
        "results": [
            {
                "query": query.id,
                "terms": query_terms[query.id],
                "hits": [
                    entry[6].to_json(rank) for rank, entry in enumerate(best[query.id], start=1)
                ],
            }
            for query in query_set.queries
        ],
    }
    return {
        **core,
        "digest": digest(canonical_json(core)),
        "measurements": {
            "load_seconds": round(load_seconds, 3),
            "search_seconds": round(search_seconds, 3),
            "python": platform.python_version(),
            "platform": platform.platform(terse=True),
        },
    }


def _searches(query: Query, source: Source) -> bool:
    return query.sources is None or source.id in query.sources
