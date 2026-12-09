"""Step 3: bounded priors from the Mathlib that Physlib uses, and candidate fusion, on
the tuning queries.

usage: python -I overlay.py <index store> <cache dir> <repo root> <native.jsonl>
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

from physrag.dense.commands import index_model, query_embedder
from physrag.dense.index import DenseIndex, Hit
from physrag.dense.store import live_index
from physrag.lookup.engine import CANDIDATES, Lookup, namespace_first
from physrag.lookup.hierarchy import LIBRARY, NAMESPACE, label_rows
from physrag.lookup.oracle import Branches, libraries_of_rows, similarities
from physrag.lookup.order import load_order
from physrag.lookup.quality import load_known_answers
from physrag.registry.loader import load_registry


def show(*parts: object, sep: str = " ", end: str = "\n", flush: bool = False) -> None:
    """Write part of the report to standard output, as print would."""
    sys.stdout.write(sep.join(str(part) for part in parts) + end)
    if flush:
        sys.stdout.flush()


store, cache, repo, native = (Path(arg) for arg in sys.argv[1:5])
FILES = [
    "benchmarks/known-answers.yaml",
    "benchmarks/query-sets/mathlib-100.yaml",
    "benchmarks/query-sets/mathlib-1000.yaml",
    "benchmarks/query-sets/mathlib-undergrad.yaml",
    "benchmarks/query-sets/mathlib-overview.yaml",
    "benchmarks/query-sets/physlib-api-maps.yaml",
]
started = time.perf_counter()
registry = load_registry(repo / "config/sources.yaml")
order = load_order(repo / "config/lookup.yaml", registry)
index = DenseIndex(live_index(store))
lookup = Lookup(index, order, registry.sources)
libraries = libraries_of_rows(lookup)
labels = label_rows(index.rows, libraries, {})
# Namespaces are routed within a library, so each library's part of a namespace is its own branch.
labels["libns"] = [
    None if lib is None else f"{lib}|{ns}"
    for lib, ns in zip(labels[LIBRARY], labels[NAMESPACE], strict=False)
]
branches = Branches(labels)
V = np.asarray(index.vectors)
rows = index.rows
names = [str(r[4]) for r in rows]
show(f"opened in {time.perf_counter() - started:.1f}s", flush=True)

queries = []
for file in FILES:
    for known in load_known_answers(repo / file, order):
        if not known.held_out:
            queries.append((file, known))
show(len(queries), "tuning queries", flush=True)

qcache = cache.parent / "hier" / "tuning-vectors.npy"
if qcache.exists():
    Q = np.load(qcache)
else:
    embedder = query_embedder(index, index_model(index), threads=None, cache_dir=cache)
    Q = np.concatenate([embedder.embed([k.query], query=True) for _, k in queries])
    np.save(qcache, Q)
started = time.perf_counter()
S = np.stack([similarities(lookup, Q[i : i + 1]) for i in range(len(queries))])
show(f"scores in {time.perf_counter() - started:.1f}s", flush=True)

by_name: dict[str, list[int]] = {}
for row, name in enumerate(names):
    if libraries[row]:
        by_name.setdefault(name, []).append(row)
lib_code = branches.codes[LIBRARY]
accepted = []
for _, known in queries:
    code = branches.tables[LIBRARY][known.library]
    accepted.append({r for a in known.answers for r in by_name.get(a, ()) if lib_code[r] == code})


# ---- The overlay: which Physlib, PhyslibAlpha and QuantumInfo declarations refer to each
# Mathlib declaration, by the type or the value. The file is untrusted data: parsed, never run.

ROOTS = ("Physlib", "PhyslibAlpha", "QuantumInfo")
users: dict[str, dict[str, set[str]]] = {}
by_kind: Counter = Counter()
target_module: dict[str, str] = {}
malformed = 0
records = 0
with native.open(encoding="utf-8") as handle:
    for raw in handle:
        record = json.loads(raw)
        records += 1
        source = record.get("id")
        module = record.get("module")
        if not isinstance(source, str) or not isinstance(module, str):
            malformed += 1
            continue
        root = module.split(".")[0]
        if root not in ROOTS:
            malformed += 1
            continue
        for kind in ("type", "value"):
            refs = record.get(f"{kind}References")
            if not isinstance(refs, list):
                malformed += 1
                continue
            for ref in refs:
                if not isinstance(ref, dict):
                    malformed += 1
                    continue
                target, where = ref.get("id"), ref.get("module")
                if not isinstance(target, str) or not isinstance(where, str):
                    malformed += 1
                    continue
                if not where.startswith("Mathlib."):
                    continue
                users.setdefault(target, {}).setdefault(root, set()).add(source)
                by_kind[root, kind] += 1
                target_module.setdefault(target, where)
show()
show(
    f"overlay: {records} records, {malformed} malformed, {len(users)} Mathlib declarations "
    "referred to"
)
for root in ROOTS:
    n = sum(1 for u in users.values() if root in u)
    show(
        f"  {root:13} refers to {n:6} Mathlib declarations; references by type "
        f"{by_kind[root, 'type']:7}, by value {by_kind[root, 'value']:7}"
    )
only_alpha = sum(1 for u in users.values() if "Physlib" not in u)
show(f"  referred to by PhyslibAlpha or QuantumInfo but not Physlib: {only_alpha}")

# ---- Join to the index's Mathlib rows by name.
MATHLIB = "mathlib"
math_rows = np.flatnonzero(lib_code == branches.tables[LIBRARY][MATHLIB])
math_names = {names[r]: r for r in math_rows}
joined = {name: math_names[name] for name in users if name in math_names}
show(
    f"join: {len(joined)} of {len(users)} referred-to names are Mathlib rows of the index "
    f"({len(joined) / len(users):.1%}); the index has {len(math_rows)} Mathlib rows"
)
missing = [name for name in users if name not in math_names]
patterns = Counter()
for name in missing:
    last = name.rsplit(".", 1)[-1]
    if "_private" in name:
        patterns["private"] += 1
    elif last.startswith("_") or "proof_" in last or "match_" in last or last.startswith("eq_"):
        patterns["auxiliary (_x, proof_n, match_n, eq_n)"] += 1
    elif last.startswith("inst"):
        patterns["instance (inst...)"] += 1
    else:
        patterns["other"] += 1
show("  not in the index:", dict(patterns))
weight_all = sum(sum(len(s) for s in u.values()) for u in users.values())
weight_joined = sum(sum(len(s) for s in users[n].values()) for n in joined)
show(f"  by uses: {weight_joined / weight_all:.1%} of (user, Mathlib declaration) pairs join")
quantum_rows = sum(1 for r in rows if str(r[1]).startswith("QuantumInfo/"))
show(f"  index rows under QuantumInfo/: {quantum_rows}")


def counts(roots: tuple[str, ...]) -> np.ndarray:
    n = np.zeros(len(rows), np.float32)
    for name, row in joined.items():
        n[row] = len(set().union(*(users[name].get(r, set()) for r in roots)))
    return n


n_physlib = counts(("Physlib",))
n_all = counts(ROOTS)
show(
    f"  Mathlib rows used by Physlib: {int((n_physlib > 0).sum())}; by any of the three: "
    f"{int((n_all > 0).sum())}"
)


def boosted(rows_: np.ndarray, scores: np.ndarray) -> list[int]:
    k = min(CANDIDATES, len(rows_))
    top = np.argpartition(-scores, k - 1)[:k]
    order_ = top[np.lexsort((rows_[top], -scores[top]))]
    hits = [Hit(int(rows_[j]), float(scores[j])) for j in order_]
    return [hit.row for hit in namespace_first(hits, names.__getitem__, CANDIDATES)]


def first_accepted(i: int, ranked: list[int]) -> int | None:
    for position, row in enumerate(ranked, start=1):
        if row in accepted[i]:
            return position
    return None


def totals(ranks: list[int | None]) -> str:
    n = len(ranks)
    found = [sum(1 for r in ranks if r is not None and r <= c) for c in (1, 5, 10, 200)]
    mrr = sum(1 / r for r in ranks if r is not None and r <= 10) / n if n else 0.0
    return (
        f"first {found[0]:4} top5 {found[1]:4} top10 {found[2]:4} top200 {found[3]:4} MRR {mrr:.3f}"
    )


maths = [i for i, (_, known) in enumerate(queries) if known.library == MATHLIB and accepted[i]]
unanswerable = sum(
    1 for i, (_, known) in enumerate(queries) if known.library == MATHLIB and not accepted[i]
)
used_any = n_all > 0
reused = [i for i in maths if any(used_any[r] for r in accepted[i])]
fresh = [i for i in maths if i not in set(reused)]
show()
show(f"Mathlib tuning queries: {len(maths)} with an answer in the index ({unanswerable} without);")
show(
    f"  {len(reused)} have an answer Physlib, PhyslibAlpha or QuantumInfo refers to; {len(fresh)} "
    "have none"
)
files = Counter(queries[i][0].rsplit("/", 1)[-1] for i in reused)
show("  reused, by file:", dict(files))


def prior_rank(i: int, prior: np.ndarray, beta: float) -> int | None:
    scores = S[i][math_rows] + beta * prior[math_rows]
    return first_accepted(i, boosted(math_rows, scores))


def fusion_rank(i: int, subset: np.ndarray, weight: float, k: int = 60) -> int | None:
    first = boosted(math_rows, S[i][math_rows])
    fused = {row: 1 / (k + r) for r, row in enumerate(first, start=1)}
    second = boosted(subset, S[i][subset])
    for r, row in enumerate(second, start=1):
        fused[row] = fused.get(row, 0.0) + weight / (k + r)
    ranked = sorted(fused, key=lambda row: (-fused[row], row))[:CANDIDATES]
    return first_accepted(i, ranked)


def report(label: str, rank_of) -> None:
    ranks = {i: rank_of(i) for i in maths}
    parts = [f"  {label:44}"]
    for group in (maths, reused, fresh):
        parts.append(totals([ranks[i] for i in group]))
    show(parts[0])
    show("      all      ", parts[1])
    show("      reused   ", parts[2])
    show("      not used ", parts[3], flush=True)
    return ranks


started = time.perf_counter()
show()
base = report("the lookup", lambda i: prior_rank(i, n_all, 0.0))
indicator = (n_all > 0).astype(np.float32)
log_count = np.minimum(1.0, np.log1p(n_all) / np.log1p(32.0)).astype(np.float32)
log_physlib = np.minimum(1.0, np.log1p(n_physlib) / np.log1p(32.0)).astype(np.float32)
results = {}
for label, prior in (
    ("used at all", indicator),
    ("log uses, capped at 32", log_count),
    ("log uses by Physlib only, capped", log_physlib),
):
    for beta in (0.005, 0.01, 0.02):
        results[label, beta] = report(
            f"prior: {label}, beta {beta}",
            lambda i, prior=prior, beta=beta: prior_rank(i, prior, beta),
        )
subset = math_rows[used_any[math_rows]]
for weight in (0.5, 1.0):
    results["fusion", weight] = report(
        f"fusion with the used subset, weight {weight}",
        lambda i, weight=weight: fusion_rank(i, subset, weight),
    )


def paired(a: dict, b: dict) -> str:
    def mrr(r):
        return 0.0 if r is None or r > 10 else 1 / r

    wins = sum(1 for i in maths if mrr(b[i]) > mrr(a[i]))
    losses = sum(1 for i in maths if mrr(b[i]) < mrr(a[i]))
    return f"{wins} wins, {losses} losses"


show()
for key, ranks in results.items():
    show(f"  paired against the lookup, {key}: {paired(base, ranks)}")
show(f"done in {time.perf_counter() - started:.0f}s")
