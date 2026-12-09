"""Known-answer files built from lists that others wrote, for ``physrag quality``
(docs/lookup.md, "Query sets").

- Mathlib's ``docs/100.yaml`` and ``docs/1000.yaml``: each theorem's title, answered by
  the declarations listed for it.
- Mathlib's ``docs/undergrad.yaml`` and ``docs/overview.yaml``: each topic, answered by
  the declarations listed for it.
- Physlib's ``API-map.md`` files: each passage of a Content section that ends in citations
  of Lean references, answered by the declarations those references name.

A query keeps only the answers that the index holds, in one library: the library of the
first of them. Everything read is untrusted text. It is parsed as strict YAML or as plain
text, never run, and becomes query words and declaration names.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Final, TextIO

import yaml

from physrag.benchmark.common import clean, root_module
from physrag.dense.index import DenseIndex, DenseIndexError
from physrag.dense.store import StoreError, live_index
from physrag.documents import DocumentInvalid, parse_yaml
from physrag.lookup.order import LibraryRoot, LookupOrder
from physrag.lookup.quality import KnownAnswer
from physrag.registry.models import Source
from physrag.resolve.git import CachedRepository, GitError, RemoteCache

MATHLIB: Final = "mathlib"
PHYSLIB: Final = "physlib"
SNAPSHOT_CACHE: Final = "snapshots"
MAX_UPSTREAM_BYTES: Final = 1024 * 1024
MAX_API_MAPS: Final = 1000
MAX_QUERIES: Final = 1000  # the known-answer schema's limit per file
MAX_ANSWERS: Final = 20  # and per query
MAX_ANSWER_CHARS: Final = 300
MAX_QUERY_CHARS: Final = 1000
MIN_PASSAGE_WORDS: Final = 3
MAX_ID_CHARS: Final = 63
MATHLIB_LISTS: Final = (("100", "m100"), ("1000", "m1000"))
MATHLIB_TOPICS: Final = (("undergrad", "under"), ("overview", "over"))
API_MAP: Final = "API-map.md"

_SECTION: Final = re.compile(r"^## ", re.MULTILINE)
_REFERENCE: Final = re.compile(r"(\d{1,6})\.\s+(\S+\.lean)\s*(?:[\u2014\u2013-]+\s*)?(.*)")
_CITATIONS: Final = re.compile(r"(?:\s*\[\d{1,6}\])+")
_EXTERNAL: Final = re.compile(r"\{\d{1,6}\}")
_CODE: Final = re.compile(r"`([^`\n]+)`")


class SetsFailed(Exception):
    """A query set could not be built."""


@dataclass(frozen=True, slots=True)
class Holdings:
    """The declarations an index holds: each library's names, and for each file of each
    source, its library and names."""

    names: Mapping[str, frozenset[str]]
    files: Mapping[tuple[str, str], tuple[str, tuple[str, ...]]]


@dataclass(slots=True)
class QuerySet:
    """One file's queries, by ID in the order found, and a count of the queries left out
    and the answers changed, by reason."""

    name: str
    queries: dict[str, KnownAnswer] = field(default_factory=dict)
    left_out: Counter[str] = field(default_factory=Counter)


def holdings(
    rows: Sequence[Sequence[object]], order: LookupOrder, sources: Sequence[Source]
) -> Holdings:
    """What the index rows ``[source, path, line, kind, name]`` hold, by library and file.
    Rows outside every library of the lookup order are left out."""
    library_of = order.library_of()
    by_id = {source.id: source for source in sources}
    names: defaultdict[str, set[str]] = defaultdict(set)
    files: dict[tuple[str, str], tuple[str, list[str]]] = {}
    for source_id, path, _line, _kind, name in rows:
        source = by_id.get(str(source_id))
        module = None if source is None else root_module(source, str(path))
        library = None if module is None else library_of.get(LibraryRoot(str(source_id), module))
        if library is None:
            continue
        names[library.id].add(str(name))
        files.setdefault((str(source_id), str(path)), (library.id, []))[1].append(str(name))
    return Holdings(
        names={library: frozenset(held) for library, held in names.items()},
        files={key: (library, tuple(held)) for key, (library, held) in files.items()},
    )


def _ident(prefix: str, words: str, key: str) -> str:
    """A query ID: the prefix, the words as a slug, and a digest of ``key``."""
    digest = hashlib.sha256(key.encode()).hexdigest()[:10]
    room = MAX_ID_CHARS - len(prefix) - len(digest) - 2
    slug = re.sub(r"[^a-z0-9]+", "-", words.casefold()).strip("-")[:room].strip("-")
    return f"{prefix}-{slug}-{digest}" if slug else f"{prefix}-{digest}"


def _names(value: object) -> list[str]:
    """The declaration names a list entry gives: one name, or a list of them."""
    listed = value if isinstance(value, list) else [value]
    return [item.strip() for item in listed if isinstance(item, str) and item.strip()]


def add(
    found: QuerySet, ident: str, words: str, *, maths: bool, answers: Sequence[tuple[str, str]]
) -> None:
    """Add a query whose answers are the ``(library, name)`` pairs the index holds, in the
    order listed. A query found again under the same ID gains its answers."""
    text = " ".join(words.split())
    if any(unicodedata.category(char) == "Cc" for char in text):
        found.left_out["has a control character"] += 1
        return
    if len(text) > MAX_QUERY_CHARS:
        found.left_out[f"longer than {MAX_QUERY_CHARS} characters"] += 1
        return
    usable = [(library, name) for library, name in answers if len(name) <= MAX_ANSWER_CHARS]
    if not usable:
        found.left_out["no answer in the index"] += 1
        return
    earlier = found.queries.get(ident)
    library = usable[0][0] if earlier is None else earlier.library
    names = [] if earlier is None else list(earlier.answers)
    names = list(dict.fromkeys([*names, *(name for lib, name in usable if lib == library)]))
    if any(lib != library for lib, _ in usable):
        found.left_out["answers in a second library dropped"] += 1
    if len(names) > MAX_ANSWERS:
        found.left_out[f"answers cut to {MAX_ANSWERS}"] += 1
        names = names[:MAX_ANSWERS]
    if earlier is not None:
        found.left_out["found again, answers joined"] += 1
    found.queries[ident] = KnownAnswer(ident, text, maths, library, tuple(names))


def _mapping(text: str, what: str) -> Mapping[str, object]:
    try:
        document = parse_yaml(text, what, keys_as_text=True)
    except DocumentInvalid as invalid:
        problems = "; ".join(f"{p.location}: {p.message}" for p in invalid.problems)
        raise SetsFailed(f"{what}: {problems}") from None
    if not isinstance(document, dict):
        raise SetsFailed(f"{what}: not a mapping")
    return document


def mathlib_list(
    text: str, found: QuerySet, *, prefix: str, library: str, held: frozenset[str], what: str
) -> None:
    """Queries from a theorem list: each entry's ``title``, answered by its ``decl`` and
    ``decls``."""
    for key, entry in _mapping(text, what).items():
        if not isinstance(entry, dict) or not isinstance(entry.get("title"), str):
            found.left_out["not a theorem with a title"] += 1
            continue
        listed = _names(entry.get("decl")) + _names(entry.get("decls"))
        if not listed:
            found.left_out["no declaration listed"] += 1
            continue
        title = str(entry["title"])
        answers = [(library, name) for name in listed if name in held]
        add(found, _ident(prefix, title, key), title, maths=True, answers=answers)


def _leaves(tree: Mapping[str, object]) -> Iterator[tuple[tuple[str, ...], object]]:
    """Each value that is not a mapping, with the keys leading to it, in document order."""
    stack: list[tuple[tuple[str, ...], object]] = [((), tree)]
    while stack:
        path, node = stack.pop()
        if isinstance(node, dict):
            stack.extend(((*path, key), child) for key, child in reversed(node.items()))
        else:
            yield path, node


def mathlib_topics(
    text: str, found: QuerySet, *, prefix: str, library: str, held: frozenset[str], what: str
) -> None:
    """Queries from a topic tree: each topic's name, answered by the declarations given
    for it."""
    for path, value in _leaves(_mapping(text, what)):
        listed = _names(value)
        if not listed:
            found.left_out["no declaration listed"] += 1
            continue
        answers = [(library, name) for name in listed if name in held]
        add(found, _ident(prefix, path[-1], "/".join(path)), path[-1], maths=True, answers=answers)


def _sections(text: str) -> list[tuple[str, str]]:
    """The ``## `` sections of a Markdown file, as heading and body."""
    sections = []
    for part in _SECTION.split(text)[1:]:
        heading, _, body = part.partition("\n")
        sections.append((heading.strip(), body))
    return sections


def _references(text: str) -> dict[int, tuple[str, list[str]]]:
    """``n. path.lean — `name`, `name``, a list item that may run on to more lines, as
    ``{n: (path, names)}``. A blank line ends an item."""
    references: dict[int, tuple[str, list[str]]] = {}
    current: int | None = None
    for line in text.splitlines():
        stripped = line.strip()
        item = _REFERENCE.fullmatch(stripped)
        if item:
            current = int(item[1])
            references[current] = (item[2], _CODE.findall(item[3]))
        elif not stripped:
            current = None
        elif current is not None:
            references[current][1].extend(_CODE.findall(stripped))
    return references


def api_map(text: str, found: QuerySet, *, path: str, source: str, held: Holdings) -> None:
    """Queries from an API map: each passage of its Content sections that ends in
    citations ``[n]``, answered by the declarations of the cited Lean references. A
    reference names declarations by their last parts, so a name matches each declaration
    of the file that ends with it."""
    sections = _sections(text)
    references = _references(
        "\n\n".join(body for heading, body in sections if heading.startswith("Lean References"))
    )
    content = "\n".join(body for heading, body in sections if heading.startswith("Content"))
    lines = (line for line in content.splitlines() if not line.lstrip().startswith("#"))
    words = " ".join(_EXTERNAL.sub("", " ".join(lines)).split())
    area = PurePosixPath(path).parent.name
    start = 0
    for citations in _CITATIONS.finditer(words):
        passage = words[start : citations.start()].strip()
        start = citations.end()
        numbers = [int(number) for number in re.findall(r"\d+", citations.group())]
        if len(passage.split()) < MIN_PASSAGE_WORDS:
            found.left_out["passage too short"] += 1
            continue
        cited = [references[number] for number in numbers if number in references]
        if not cited:
            found.left_out["cites no Lean reference"] += 1
            continue
        answers: list[tuple[str, str]] = []
        for file, short_names in cited:
            library, in_file = held.files.get((source, file), ("", ()))
            for short in short_names:
                short = short.strip()
                answers += [
                    (library, name)
                    for name in in_file
                    if name == short or name.endswith("." + short)
                ]
        add(found, _ident("api", area, f"{path}\n{passage}"), passage, maths=False, answers=answers)


def held_out(ident: str) -> bool:
    """The rule of benchmarks/known-answers.yaml."""
    return hashlib.sha256(ident.encode()).digest()[0] % 2 == 1


def render(found: QuerySet, header: Sequence[str]) -> list[tuple[str, bytes]]:
    """The set's files, at most :data:`MAX_QUERIES` queries each, as ``(name, bytes)``.
    A set larger than that is split into ``name-1``, ``name-2`` and so on."""
    queries = [
        {
            "id": query.id,
            "query": query.query,
            "maths": query.maths,
            "library": query.library,
            "answers": list(query.answers),
        }
        for query in found.queries.values()
    ]
    parts = [queries[start : start + MAX_QUERIES] for start in range(0, len(queries), MAX_QUERIES)]
    files = []
    for number, part in enumerate(parts, start=1):
        name = found.name if len(parts) == 1 else f"{found.name}-{number}"
        body = yaml.safe_dump(
            {"schema_version": 1, "queries": part},
            allow_unicode=True,
            sort_keys=False,
            width=100,
        )
        comments = "".join(f"# {line}".rstrip() + "\n" for line in header)
        files.append((f"{name}.yaml", (comments + "\n" + body).encode("utf-8")))
    return files


def _left_out(found: QuerySet) -> str:
    return ", ".join(f"{count} {reason}" for reason, count in sorted(found.left_out.items()))


@dataclass(frozen=True, slots=True)
class _Upstream:
    """A source's files at the index's commit, read from Git objects."""

    source: Source
    repository: CachedRepository
    commit: str

    def read(self, path: str) -> str:
        data = self.repository.read_file(self.commit, path, max_bytes=MAX_UPSTREAM_BYTES)
        if data is None:
            raise SetsFailed(f"{self.source.id}@{self.commit[:12]} has no {path}")
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise SetsFailed(f"{self.source.id}:{path} is not valid UTF-8") from None

    def api_maps(self) -> list[str]:
        return list_api_maps(self.repository, self.commit)


def list_api_maps(repository: CachedRepository, commit: str) -> list[str]:
    """The paths of the files named ``API-map.md`` at ``commit``, outside hidden
    directories, in order. Raise :class:`SetsFailed` past :data:`MAX_API_MAPS`."""
    maps = sorted(
        entry.path
        for entry in repository.list_files(commit)
        if entry.kind == "blob"
        and PurePosixPath(entry.path).name == API_MAP
        and not any(part.startswith(".") for part in PurePosixPath(entry.path).parts)
    )
    if len(maps) > MAX_API_MAPS:
        raise SetsFailed(f"{len(maps)} API maps; the limit is {MAX_API_MAPS}")
    return maps


def _header(read: str, upstream: _Upstream, digest: str, found: QuerySet) -> list[str]:
    held = sum(held_out(ident) for ident in found.queries)
    lines = [
        'Known-answer queries for `physrag quality` (docs/lookup.md, "Query sets"), built',
        "by `physrag quality-sets`. Do not edit: build again.",
        "",
        f"Read from {read} in {upstream.source.url}",
        f"at commit {upstream.commit}. The words and names are theirs, under",
        f"{upstream.source.licence.spdx}. Answers are the declarations listed there that index",
        f"{digest} holds.",
        f"{len(found.queries)} queries; {held} held out, by the rule of known-answers.yaml.",
    ]
    if found.left_out:
        lines.append(f"Left out or changed: {_left_out(found)}.")
    return lines


def collect(
    upstream: Mapping[str, _Upstream], held: Holdings, mathlib: str
) -> list[tuple[QuerySet, str, str]]:
    """Every query set, with its source and what it was read from."""
    built = []
    names = held.names.get(mathlib, frozenset())
    for reader, lists in ((mathlib_list, MATHLIB_LISTS), (mathlib_topics, MATHLIB_TOPICS)):
        for name, prefix in lists:
            path = f"docs/{name}.yaml"
            found = QuerySet(f"mathlib-{name}")
            text = upstream[MATHLIB].read(path)
            reader(text, found, prefix=prefix, library=mathlib, held=names, what=path)
            built.append((found, MATHLIB, path))
    found = QuerySet("physlib-api-maps")
    maps = upstream[PHYSLIB].api_maps()
    for path in maps:
        api_map(upstream[PHYSLIB].read(path), found, path=path, source=PHYSLIB, held=held)
    built.append((found, PHYSLIB, f"the {len(maps)} files named {API_MAP}"))
    return built


def build_query_sets(
    index_dir: Path,
    out_dir: Path,
    *,
    order: LookupOrder,
    sources: Sequence[Source],
    cache_dir: Path,
    out: TextIO,
    protocols: tuple[str, ...] = ("https",),
    url_map: Mapping[str, str] | None = None,
) -> int:
    """Build every query set from the index's Mathlib and Physlib commits and write them to
    ``out_dir``. ``protocols`` and ``url_map`` are for tests."""
    try:
        index = DenseIndex(live_index(index_dir), verify=False)
        if index.manifest["parameters"].get("sample") is not None:
            raise SetsFailed("the index holds only a sample; build the sets from a full index")
        mathlib = order.library_of().get(LibraryRoot(MATHLIB, "Mathlib"))
        if mathlib is None:
            raise SetsFailed("the lookup order has no library for the Mathlib root")
        commits = {str(c["source"]): str(c["commit"]) for c in index.manifest["corpus"]}
        by_id = {source.id: source for source in sources}
        cache = RemoteCache(
            cache_dir / SNAPSHOT_CACHE,
            protocols=protocols,
            url_map=dict(url_map or {}),
            partial=False,
        )
        upstream: dict[str, _Upstream] = {}
        for source_id in (MATHLIB, PHYSLIB):
            if source_id not in commits or source_id not in by_id:
                raise SetsFailed(f"the index has no {source_id} declarations")
            repository = cache.repository(by_id[source_id].url)
            repository.fetch_commit(commits[source_id])
            upstream[source_id] = _Upstream(by_id[source_id], repository, commits[source_id])
        files = []
        held = holdings(index.rows, order, sources)
        for found, source_id, read in collect(upstream, held, mathlib.id):
            header = _header(read, upstream[source_id], str(index.manifest["digest"]), found)
            files += render(found, header)
            out.write(f"{found.name}: {len(found.queries)} queries")
            out.write(f"; left out or changed: {_left_out(found)}\n" if found.left_out else "\n")
        out_dir.mkdir(parents=True, exist_ok=True)
        for name, data in files:
            (out_dir / name).write_bytes(data)
    except (SetsFailed, GitError, DenseIndexError, StoreError) as error:
        out.write(f"error: {clean(str(error), 500)}\n")
        return 1
    except OSError as error:
        out.write(f"error: cannot write the sets: {error.strerror or error}\n")
        return 1
    out.write(f"Wrote {len(files)} file(s) to {out_dir.as_posix()}.\n")
    return 0
