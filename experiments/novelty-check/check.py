"""Score each PhyslibFrontier ticket against file overviews. See README.md.

python3 -I check.py read PHYSLIB FRONTIER OUT.json     # standard library only
python check.py score OUT.json MODELS_DIR > scores.json # needs PhysRAG's `dense` extra
"""

import csv
import json
import math
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).parent


def say(line):
    sys.stdout.write(f"{line}\n")


def overview(text):
    """A file's title, overview and key results: its first module doc, up to the contents."""
    found = re.search(r"/-!(.*?)-/", text, re.S)
    text = found[1] if found else ""
    return re.split(r"##+ *(?:iii\.|iv\.|v\.)? *(?:Table of contents|References)", text)[0]


def ticket(text):
    title, _, body = text.partition("\n")
    body = re.split(r"\n(?:Physlib folder:|Reference:|---)", body)[0]
    pieces = re.split(r"(?<=[.!?])\s+|\n\n+", body)
    return [title.lstrip("# ")] + [" ".join(p.split()) for p in pieces if len(p.split()) > 3]


def read(physlib, frontier, out):
    files = {}
    roots = [(physlib, d) for d in ("Physlib", "PhyslibAlpha", "QuantumInfo")]
    for root, top in [*roots, (frontier, "PhyslibFrontier")]:
        for path in sorted((Path(root) / top).rglob("*.lean")):
            name = path.relative_to(root).as_posix()
            if "/TauCeti/" not in name and (text := overview(path.read_text("utf8"))).strip():
                files[name] = " ".join(re.findall(r"[A-Z]?[a-z]+|[A-Z]+", name)) + "\n" + text
    tickets = {p.stem: ticket(p.read_text("utf8")) for p in Path(frontier).glob("Directions/*.md")}
    for p in Path(frontier).glob("Questions/*/Question.md"):
        tickets[p.parent.name] = ticket(p.read_text("utf8"))
    Path(out).write_text(json.dumps({"files": files, "tickets": tickets}), "utf8")
    say(f"{len(files)} files, {len(tickets)} tickets")


def words(text):
    # shortcut: crude stemming (plural s, -ised/-ized), a real stemmer if words is ever built
    found = re.findall(r"[a-z]{3,}", text.lower())
    return [
        re.sub(r"s$", "", w.replace("isation", "ization").replace("ised", "ized")) for w in found
    ]


def tfidf(texts, frequency, total):
    rows = []
    for text in texts:
        row = {
            w: (1 + math.log(n)) * math.log(total / frequency[w])
            for w, n in Counter(words(text)).items()
            if frequency[w]
        }
        size = math.sqrt(sum(v * v for v in row.values())) or 1
        rows.append({w: v / size for w, v in row.items()})
    return rows


def vectors_of(models, texts):
    from physrag.dense import embed
    from physrag.dense.models import LOOKUP_MODEL, MODELS

    return embed.load(MODELS[LOOKUP_MODEL], Path(models), max_tokens=256, threads=2).embed(texts)


def score(data, models):
    import numpy as np

    from physrag.dense.models import LOOKUP_MODEL, MODELS, fetch

    data = json.loads(Path(data).read_text("utf8"))
    names, tickets = list(data["files"]), data["tickets"]
    texts = list(data["files"].values())
    frequency = Counter(w for t in texts for w in set(words(t)))
    docs = tfidf(texts, frequency, len(texts))
    model = MODELS[LOOKUP_MODEL]
    fetch(model, Path(models))
    cut = [t[:1500] for t in texts]
    asked = [[model.query_prefix + p for p in pieces] for pieces in tickets.values()]
    with ProcessPoolExecutor(5) as pool:
        parts = pool.map(vectors_of, [models] * 24, [cut[i::24] for i in range(24)])
        questions = pool.submit(vectors_of, models, [a for one in asked for a in one])
        vectors = np.empty((len(cut), model.dimensions), np.float32)
        for i, part in enumerate(parts):
            vectors[i::24] = part
        pieces_of = np.split(questions.result(), np.cumsum([len(a) for a in asked])[:-1])
    matrices = {}
    for (name, pieces), asked_vectors in zip(tickets.items(), pieces_of, strict=True):
        query = tfidf([" ".join(pieces)], frequency, len(texts))[0]
        by_words = np.array([sum(v * d.get(w, 0) for w, v in query.items()) for d in docs])
        by_piece = asked_vectors @ vectors.T
        matrices[name] = (by_words, by_piece)
    labels = list(csv.DictReader((HERE / "labels.tsv").open(encoding="utf8"), delimiter="\t"))
    if {r["ticket"] for r in labels} != set(tickets):
        raise SystemExit("labels.tsv and the tickets differ")
    ours = np.array([not n.startswith("PhyslibFrontier/") for n in names])
    cases = [(r, "library", ours) for r in labels]
    cases += [
        (r, "with Frontier", np.ones(len(names), bool))
        for r in labels
        if r["label"] == "new" and r["files"]
    ]
    rows = []
    for row, against, allowed in cases:
        by_words, by_piece = matrices[row["ticket"]]
        # A ticket's score by meaning: each sentence's best file, averaged.
        # A file's score by meaning: its mean over the sentences.
        rows.append(
            {
                "ticket": row["ticket"],
                "against": against,
                "label": "covered" if against == "with Frontier" else row["label"],
                "wanted": row["files"].split()
                if against == "with Frontier" or row["label"] != "new"
                else [],
                "words": float(by_words[allowed].max()),
                "meaning": float(by_piece[:, allowed].max(1).mean()),
                "files": {
                    "words": np.where(allowed, by_words, -1),
                    "meaning": np.where(allowed, by_piece.mean(0), -1),
                },
            }
        )
    for kind in ("words", "meaning"):
        values = np.array([r[kind] for r in rows])
        for r in rows:
            r["z " + kind] = (r[kind] - values.mean()) / values.std()
    for r in rows:
        r["both"] = float(r.pop("z words") + r.pop("z meaning")) / 2
        ranks = [(-f).argsort().argsort() for f in r["files"].values()]
        r["files"]["both"] = 1 / (60 + ranks[0]) + 1 / (60 + ranks[1])
        for kind, f in r["files"].items():
            order = np.argsort(-f)
            hits = [
                i for i, j in enumerate(order) if any(names[j].startswith(w) for w in r["wanted"])
            ]
            r["rank " + kind] = hits[0] + 1 if hits else None
            r["top " + kind] = [names[j] for j in order[:3]]
        del r["files"]
    say(json.dumps(rows, indent=1, ensure_ascii=False))


def report(path):
    rows = json.loads(Path(path).read_text("utf8"))
    for kind in ("words", "meaning", "both"):
        wanted = [r["rank " + kind] or 10**6 for r in rows if r["wanted"]]
        of = {k: [r[kind] for r in rows if r["label"] == k] for k in ("covered", "started", "new")}
        cut = min(of["covered"])
        held = {k: f"{sum(s >= cut for s in of[k])} of {len(of[k])} {k}" for k in of}
        found = "/".join(str(sum(w <= k for w in wanted)) for k in (1, 5, 10))
        say(f"{kind}: labelled file in top 1/5/10 for {found} of {len(wanted)}")
        say(f"  a cut-off that holds {held['covered']} holds {held['started']}, {held['new']}")
    for r in sorted(rows, key=lambda r: -r["both"]):
        ranks = "/".join(str(r["rank " + kind]) for kind in ("words", "meaning", "both"))
        scores = f"{r['both']:+.2f} {r['words']:.2f} {r['meaning']:.2f}"
        say(f"{scores} {r['label']:8} {r['against']:13} {r['ticket'][:40]:40} rank {ranks}")
        say(f"    {r['top both'][0]}")


if __name__ == "__main__":
    {"read": read, "score": score, "report": report}[sys.argv[1]](*sys.argv[2:])
