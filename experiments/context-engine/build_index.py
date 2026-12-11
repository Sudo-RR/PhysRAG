"""Build the experimental V2 index from City's authoritative declaration records.

Every row of the index is a public, non-generated kernel declaration from City's frozen v1
release, under the same source roots and exclusions as the frozen V1 index, embedded with
the same model. Beside the index it writes ``evidence.bin`` and ``evidence-offsets.npy``:
one canonical JSON object per row with the declaration's module, docstring and complete
elaborated signature, for ``physrag context``.

    python build_index.py BUNDLE V1_STORE MODELS_DIR OUT_DIR [--representation a|b]

``b`` (the default) embeds the authoritative text: kind and name, the name's words, the
module, the docstring and City's elaborated signature. ``a`` keeps V1's text where the
declaration is in V1 and has no other text, so it is used only to compare.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

from physrag.benchmark.common import canonical_json, digest
from physrag.dense import embed
from physrag.dense.index import (
    DIGESTS,
    MANIFEST,
    OFFSETS,
    RECORDS,
    SCHEMA_VERSION,
    TEXTS,
    VECTORS,
    DenseIndex,
    _reuse_map,
    _sha256,
    _write_texts,
    _write_vectors,
    text_digests,
)
from physrag.dense.models import LOOKUP_MODEL, MODELS
from physrag.dense.records import name_words
from physrag.dense.store import live_index
from physrag.graph.city import open_bundle

EVIDENCE, EVIDENCE_OFFSETS = "evidence.bin", "evidence-offsets.npy"
KINDS = {"theorem", "definition", "structure", "class", "inductive", "instance", "axiom", "opaque"}
REPRESENTATION = {"id": "city-declaration", "version": 1}


def show(*parts: object) -> None:
    sys.stdout.write(" ".join(str(p) for p in parts) + "\n")
    sys.stdout.flush()


def keep(d: dict[str, Any], roots: list[str], exclude: list[str], seen: set[str]) -> str:
    """Why a declaration is left out, or "" to keep it."""
    name, module = str(d["id"]), str(d.get("module") or "")
    path = str(d.get("path") or "")
    if d.get("private"):
        return "private"
    if d.get("generated"):
        return "generated"
    if d.get("kind") not in KINDS:
        return f"kind {d.get('kind')}"
    if path.split("/", 1)[0] not in roots:
        return "outside roots"
    if any(module == e or module.startswith(e + ".") for e in exclude):
        return "excluded"
    if name in seen:
        return "duplicate"
    return ""


class _Pool:
    """Several indexes' digests and vectors, one after another, as one donor."""

    def __init__(self, donors: list[DenseIndex]) -> None:
        self.digests = np.concatenate([np.asarray(d.digests) for d in donors])
        self.vectors = np.concatenate([np.asarray(d.vectors) for d in donors])


def text_b(d: dict[str, Any]) -> str:
    name = str(d["id"])
    parts = [f"{d['kind']} {name}", name_words(name), str(d["module"])]
    parts += [str(d.get("docstring") or "").strip(), str(d["statement"]).strip()]
    return "\n".join(p for p in parts if p)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("bundle", type=Path)
    parser.add_argument("v1_store", type=Path)
    parser.add_argument("models_dir", type=Path)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--representation", choices=("a", "b"), default="b")
    parser.add_argument(
        "--donor",
        type=Path,
        action="append",
        default=[],
        help="another store or index whose vectors are reused where a text's digest matches",
    )
    args = parser.parse_args()
    if args.out_dir.exists():
        raise SystemExit(f"{args.out_dir} exists")
    started = time.perf_counter()
    v1 = DenseIndex(live_index(args.v1_store))
    v1_text: dict[tuple[str, str], str] = {}
    if args.representation == "a":
        for row, r in enumerate(v1.rows):
            v1_text.setdefault((str(r[0]), str(r[4])), v1.text(row))
    bundle = open_bundle(args.bundle)
    libraries = {lib.source: lib for lib in bundle.libraries}
    rows: list[list[object]] = []
    texts: list[str] = []
    evidence: list[str] = []
    corpus: list[dict[str, Any]] = []
    for entry in v1.manifest["corpus"]:
        source = str(entry["source"])
        library = libraries[source]
        if library.revision != entry["commit"]:
            raise SystemExit(f"{source}: City has {library.revision}, V1 has {entry['commit']}")
        first, seen, why = len(rows), set[str](), Counter[str]()
        kinds = Counter[str]()
        for shard in bundle.shards(library):
            for d in shard["declarations"]:
                reason = keep(d, list(entry["roots"]), list(entry["exclude"]), seen)
                why[reason or "kept"] += 1
                if reason:
                    continue
                name = str(d["id"])
                seen.add(name)
                kinds[str(d["kind"])] += 1
                rows.append([source, d["path"], d.get("line") or 0, d["kind"], name])
                b = text_b(d)
                texts.append(v1_text.get((source, name), b) if v1_text else b)
                evidence.append(
                    json.dumps(
                        [d["module"], d.get("docstring") or "", d["statement"]],
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
                )
        show(f"{source}: {dict(why)}; kinds kept {dict(kinds)}")
        corpus.append({**entry, "declarations": len(rows) - first, "rows": [first, len(rows)]})
    read_seconds = time.perf_counter() - started
    model = MODELS[LOOKUP_MODEL]
    embedder = embed.load(model, args.models_dir, max_tokens=512, batch_size=32)
    lengths = [len(t) for t in texts]
    show(
        f"{len(rows):,} rows; text chars p50 {int(np.median(lengths))} p99 "
        f"{int(np.percentile(lengths, 99))}; read in {read_seconds:.0f}s"
    )
    partial = args.out_dir.with_name(args.out_dir.name + ".partial")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    records_bytes = canonical_json({"schema_version": SCHEMA_VERSION, "rows": rows})
    (partial / RECORDS).write_bytes(records_bytes)
    digests = text_digests(texts)
    np.save(partial / DIGESTS, digests, allow_pickle=False)
    _write_texts(texts, partial / TEXTS, partial / OFFSETS)
    _write_texts(evidence, partial / EVIDENCE, partial / EVIDENCE_OFFSETS)
    donors = [v1] + [DenseIndex(live_index(path)) for path in args.donor]
    pooled = _Pool(donors)
    reuse = _reuse_map(digests, pooled)  # type: ignore[arg-type]
    last = [0.0]

    def progress(done: int, total: int) -> None:
        if time.perf_counter() - last[0] > 120:
            last[0] = time.perf_counter()
            show(f"embedded {done:,} of {total:,}")

    seconds = _write_vectors(embedder, texts, partial / VECTORS, progress, reuse, pooled.vectors)
    core: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "kind": "dense-index",
        "model": embedder.model.fingerprint(),
        "representation": REPRESENTATION if args.representation == "b" else {"id": "v1-or-city"},
        "extraction": {"id": "city-frozen-v1", "bundle": bundle.sha256},
        "parameters": {**v1.manifest["parameters"], "max_tokens": embedder.max_tokens},
        "corpus": corpus,
        "count": len(rows),
        "files": {
            VECTORS: _sha256(partial / VECTORS),
            DIGESTS: _sha256(partial / DIGESTS),
            TEXTS: _sha256(partial / TEXTS),
            OFFSETS: _sha256(partial / OFFSETS),
            RECORDS: digest(records_bytes),
            EVIDENCE: _sha256(partial / EVIDENCE),
            EVIDENCE_OFFSETS: _sha256(partial / EVIDENCE_OFFSETS),
        },
    }
    manifest = {
        **core,
        "digest": digest(canonical_json(core)),
        "measurements": {
            "embedded": len(texts) - len(reuse),
            "reused": len(reuse),
            "reused_from": [donor.manifest["digest"] for donor in donors],
            "embed_seconds": round(seconds, 1),
        },
    }
    (partial / MANIFEST).write_text(
        json.dumps(manifest, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    stamp = time.strftime("%Y%m%dT%H%M%S000000Z", time.gmtime())
    name = args.out_dir / stamp
    args.out_dir.mkdir(parents=True)
    partial.rename(name)
    (args.out_dir / "current.json").write_text(
        json.dumps({"current": stamp, "previous": None, "schema_version": 1}) + "\n",
        encoding="utf-8",
    )
    show(
        f"digest {manifest['digest']}; embedded {len(texts) - len(reuse):,}, reused "
        f"{len(reuse):,} in {seconds:.0f}s"
    )


if __name__ == "__main__":
    main()
