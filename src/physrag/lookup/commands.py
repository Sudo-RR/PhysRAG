"""``physrag lookup``: a declaration looked up by name or words, grouped by library.

Imported only when the command runs, so the rest of the CLI works without the ``dense``
extra.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from physrag.benchmark.common import clean
from physrag.dense.commands import MODELS_CACHE, LazyReranker, index_model, query_embedder
from physrag.dense.embed import Vectors
from physrag.dense.index import DenseIndex, DenseIndexError
from physrag.dense.models import ModelError
from physrag.dense.store import StoreError, live_index
from physrag.lookup.descriptions import load_descriptions
from physrag.lookup.engine import Answer, Lookup, LookupFailed, answer_json, statement
from physrag.lookup.keyword import keyword_indexes
from physrag.lookup.order import LookupOrder
from physrag.lookup.ranker import RankerError, ranked_inputs
from physrag.registry.models import Source


def _render(answer: Answer, index: DenseIndex, out: TextIO) -> None:
    commits = {str(corpus["source"]): str(corpus["commit"]) for corpus in index.manifest["corpus"]}
    if answer.mode == "exact":
        found = [group for group in answer.groups if group.hits]
        out.write(f"Exact name {clean(answer.query)}, found in {len(found)} library(ies).\n")
    else:
        found = list(answer.groups)
        first = f"; {answer.groups[0].library.name} first" if answer.mathematics else ""
        out.write(f"Searched by words: up to {answer.per_library} hit(s) per library{first}.\n")
        if answer.reranker is not None:
            out.write(f"Re-ranked by {answer.reranker}.\n")
    if index.manifest["parameters"].get("sample") is not None:
        out.write("This index holds only a sample of each source's declarations.\n")
    for group in found:
        out.write(f"\n{group.library.name}")
        if not group.sources:
            out.write("  no declarations in this index\n")
            continue
        out.write(
            "  " + ", ".join(f"{source}@{commits[source][:12]}" for source in group.sources) + "\n"
        )
        for rank, hit in enumerate(group.hits, start=1):
            _, path, line, kind, name = index.rows[hit.row]
            score = "" if hit.score is None else f"{hit.score:.4f}  "
            out.write(
                f"{rank:>4}  {score}{kind} {clean(str(name))}  {clean(str(path), 300)}:{line}\n"
            )
            if (shown := statement(index, hit.row)) is not None:
                out.write(f"      {shown}\n")


def run_lookup(
    index_dir: Path,
    text: str,
    *,
    order: LookupOrder,
    sources: Sequence[Source],
    mathematics: bool,
    per_library: int | None,
    verify: bool,
    threads: int | None,
    cache_dir: Path,
    as_json: bool,
    out: TextIO,
    rerank: bool = False,
    combined: bool = False,
    ranked: Path | None = None,
) -> int:
    """Look the text up in the index and print the answer. The models are loaded only for a
    search in words. With ``rerank``, the pinned reranker reorders each library's best
    hits. ``ranked``, a folder of trees, makes it a ranked lookup, which is combined too."""
    combined = combined or ranked is not None
    try:
        index = DenseIndex(live_index(index_dir), verify=verify)
        model = index_model(index)
        lookup = Lookup(index, order, sources)

        def embed(query: str) -> Vectors:
            embedder = query_embedder(index, model, threads=threads, cache_dir=cache_dir)
            return embedder.embed([query], query=True)

        descriptions = load_descriptions(lookup, cache_dir / MODELS_CACHE) if combined else {}
        answer = lookup.find(
            text,
            mathematics=mathematics,
            per_library=per_library,
            embed=embed,
            rerank=LazyReranker(threads=threads, cache_dir=cache_dir)
            if rerank or combined
            else None,
            keyword=keyword_indexes(lookup, descriptions) if combined else None,
            descriptions=descriptions,
            **({} if ranked is None else ranked_inputs(index, ranked, cache_dir, threads)),
        )
    except (DenseIndexError, ModelError, LookupFailed, StoreError, RankerError) as error:
        out.write(f"error: {error}\n")
        return 1
    if as_json:
        document = answer_json(answer, index)
        out.write(json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    else:
        _render(answer, index, out)
    return 0
