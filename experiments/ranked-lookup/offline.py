"""Offline second-stage experiments on saved candidates (dump.py) and training data (train.py collect/choose/rerank).

usage: python bench.py <dump dir> <train dir> <trees dir>
"""
import json, sys, zlib
from collections import defaultdict
from pathlib import Path
import numpy as np
import lightgbm
from physrag.lookup.ranker import second_signals

DUMP, TRAIN, TREES = map(Path, sys.argv[1:4])
read = lambda p: [json.loads(l) for l in open(p, encoding="utf-8")]

def load_collected(folder):
    qs, blocks, at, cols = [], [], 0, None
    for p in sorted(folder.rglob("questions-*.jsonl")):
        f = np.load(p.with_name(p.name.replace("questions", "features")).with_suffix(".npz"))
        cols = f["columns"].tolist() or cols; blocks.append(f["x"])
        for q in read(p):
            if q["mode"] == "words":
                q["at"] = slice(at, at := at + len(q["rows"]))
            qs.append(q)
    return qs, np.concatenate(blocks), cols

# --- benchmark queries: features, first scores, reranker scores at depth 100
bq, bx, cols = load_collected(DUMP)
extra = {(r["source"], r["id"]): r for p in sorted(DUMP.rglob("rerank-*.jsonl")) for r in read(p)}
def bench_group(q, depth):
    e = extra[(q["source"], q["id"])]
    x = bx[q["at"]]; first = np.asarray(e["first"])
    where = {r: i for i, r in enumerate(q["rows"])}
    chosen = [where[r] for r in e["reranked"][:depth]]
    rest = [i for i in np.argsort(-first, kind="stable") if i not in set(chosen)]
    return x, first, chosen, np.asarray(e["scores"][:depth]), rest
# --- training questions: features, CV first scores (pools), reranker on 30
tq, tx, tcols = load_collected(TRAIN / "collected")
assert tcols == cols, "columns differ"
pools = {(p["source"], p["id"]): p for p in read(TRAIN / "chosen" / "pools.jsonl")}
tscores = {(r["source"], r["id"]): r for p in sorted((TRAIN / "scores").rglob("*.jsonl")) for r in read(p)}

def second_block(x, first_scores_chosen, chosen, read_scores):
    f = {c: x[chosen, i] for i, c in enumerate(cols)}
    s = second_signals(f, np.asarray(first_scores_chosen, dtype=float), list(read_scores))
    names = sorted(s)
    return np.column_stack([s[c] for c in names]), names

def train_groups():
    out = []
    for q in tq:
        k = (q["source"], q["id"])
        if q["mode"] != "words" or k not in pools or k not in tscores: continue
        p, sc = pools[k], tscores[k]
        where = {r: i for i, r in enumerate(q["rows"])}
        chosen = [where[r] for r in p["order"][:30]]
        X, names = second_block(tx[q["at"]], p["scores"][:30], chosen, sc["scores"])
        lab = np.array([q["names"][i] in q["right"] for i in chosen], dtype=float)
        out.append((X, lab, q["source"]))
    return out, names

def bench_groups(sources, depth):
    out = []
    for q in bq:
        if q["mode"] != "words" or q["source"] not in sources: continue
        x, first, chosen, rs, rest = bench_group(q, depth)
        X, names = second_block(x, first[chosen], chosen, rs)
        grades = q["grades"]
        lab = np.array([grades.get(q["names"][i], 0) for i in chosen], dtype=float)
        out.append(dict(q=q, X=X, lab=lab, chosen=chosen, rest=rest, rs=rs, first=first))
    return out

def mrr(groups, score_fn, by_kind=False):
    res = defaultdict(list)
    for g in groups:
        q = g["q"]; s = score_fn(g)
        order = [g["chosen"][i] for i in np.argsort(-s, kind="stable")] + g["rest"]
        right = set(q["right"])
        rr = next((1 / a for a, i in enumerate(order[:10], 1) if q["names"][i] in right), 0.0)
        res["ALL"].append(rr); res[q["kind"]].append(rr)
    return {k: round(100 * np.mean(v), 1) for k, v in res.items()} if by_kind else round(100 * np.mean(res["ALL"]), 1)

PARAMS = dict(objective="lambdarank", learning_rate=0.05, num_leaves=15, min_data_in_leaf=50,
              deterministic=True, force_row_wise=True, seed=2026, verbose=-1)
def fit(groups_xy, params, rounds):
    gs = [(X, (y > 0).astype(int) if params.get("_binary") else y.astype(int), w) for X, y, w in groups_xy if y.any()]
    p = {k: v for k, v in params.items() if not k.startswith("_")}
    return lightgbm.train(p, lightgbm.Dataset(np.concatenate([g[0] for g in gs]),
        label=np.concatenate([g[1] for g in gs]), group=[len(g[1]) for g in gs],
        weight=np.concatenate([np.full(len(g[1]), g[2]) for g in gs])), num_boost_round=rounds)

def z(v): v = np.asarray(v, float); return (v - v.mean()) / (v.std() + 1e-9)
fold = lambda q: zlib.crc32(q["id"].encode()) % 5

if __name__ == "__main__":
    shipped = lightgbm.Booster(model_file=str(TREES / "order.txt"))
    train, names = train_groups()
    assert shipped.feature_name() == names, (shipped.feature_name()[:5], names[:5])
    syn = [(X, y, 1.0) for X, y, _ in train]
    print("training groups", len(syn))
    for depth in (30, 50, 100):
        dev = bench_groups({"development"}, depth); sec = bench_groups({"queries"}, depth)
        print(f"\n== depth {depth}: development {len(dev)}, second {len(sec)}")
        row = lambda label, fn: print(f"{label:52} dev {mrr(dev, fn, True)}\n{'':52} second {mrr(sec, fn, True)}")
        row("shipped second trees", lambda g: shipped.predict(g["X"]))
        row("cross-encoder alone", lambda g: g["rs"])
        row("first trees alone", lambda g: g["first"][g["chosen"]])
        for a in (0.3, 0.6, 1.0):
            row(f"blend z(cross) + {a} z(first)", lambda g, a=a: z(g["rs"]) + a * z(g["first"][g["chosen"]]))
        if depth != 30: continue
        for label, params, rounds in (("retrained, same settings", PARAMS, 200),
                                      ("Lumen-like: 63 leaves, ff 0.8, 600 rounds", PARAMS | dict(num_leaves=63, feature_fraction=0.8), 600)):
            m = fit(syn, PARAMS | {"_binary": True} if params is PARAMS else params | {"_binary": True}, rounds)
            row(label, lambda g, m=m: m.predict(g["X"]))
    # cross-fitting on benchmark-style queries
    import os
    for depth in map(int, os.environ.get("DEPTHS", "30,50,100").split(",")):
        dev = bench_groups({"development"}, depth); sec = bench_groups({"queries"}, depth)
        for wsyn in (0.0, 0.2):
            for label, params, rounds in (("15 leaves 200", PARAMS, 200), ("63 leaves ff0.8 400", PARAMS | dict(num_leaves=63, feature_fraction=0.8), 400)):
                preds = {}
                for k in range(5):
                    tr = [(g["X"], g["lab"], 1.0) for g in dev if fold(g["q"]) != k] + [(g["X"], g["lab"], 1.0) for g in sec] + [(X, y, wsyn) for X, y, _ in syn if wsyn]
                    m = fit(tr, params | dict(label_gain=[0, 1, 3, 7]), rounds)
                    for g in dev:
                        if fold(g["q"]) == k: preds[id(g)] = m.predict(g["X"])
                dv = mrr(dev, lambda g: preds[id(g)], True)
                m = fit([(g["X"], g["lab"], 1.0) for g in dev] + [(X, y, wsyn) for X, y, _ in syn if wsyn], params | dict(label_gain=[0, 1, 3, 7]), rounds)
                sv = mrr(sec, lambda g: m.predict(g["X"]), True)
                print(f"depth {depth} syn weight {wsyn} {label}: dev (5-fold, + second set) {dv}\n{'':40} second (trained on dev) {sv}")
