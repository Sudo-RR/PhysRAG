"""The Physlib-used Mathlib overlay: read from Physlib City's native metadata as untrusted
data, kept as a file, and used as a bounded prior by physrag quality --overlay."""

from __future__ import annotations

import hashlib
import io
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml

from physrag.api.cli import build_parser, main, overlay_command, quality_command
from physrag.dense.index import DenseIndex, Hit
from physrag.lookup import overlay as overlay_module
from physrag.lookup import service as service_module
from physrag.lookup.engine import Lookup, namespace_first
from physrag.lookup.order import load_order
from physrag.lookup.overlay import (
    USES_CAP,
    WEIGHT,
    Overlay,
    OverlayError,
    Uses,
    lift,
    load_overlay,
    overlay_json,
    overlay_prior,
    overlay_summary,
    read_native,
    save_overlay,
)
from physrag.lookup.quality import load_known_answers, render, report_json
from physrag.lookup.service import LookupService
from physrag.registry.loader import load_registry
from support.dense import tiny_embedder
from support.lookup import Models, World, make_world, service_for

PHYSLIB = "a" * 40
MATHLIB = "b" * 40
EXTRACTOR = "c" * 40
REAL = ("Real", "Mathlib.Data.Real.Basic")
SUM = ("Finset.sum", "Mathlib.Algebra.BigOperators.Basic")
MATRIX = ("Matrix", "Mathlib.Data.Matrix.Defs")
NAT_ADD = ("Nat.add", "Init.Prelude")


def record(
    name: str,
    module: str,
    by_type: Sequence[tuple[str, str]] = (),
    by_value: Sequence[tuple[str, str]] = (),
) -> dict[str, Any]:
    return {
        "id": name,
        "module": module,
        "range": None,
        "statement": "theorem x : True",
        "valueAvailable": True,
        "typeReferences": [{"id": n, "module": m} for n, m in by_type],
        "valueReferences": [{"id": n, "module": m} for n, m in by_value],
    }


RECORDS = [
    record("Mechanics.energy", "Physlib.Mechanics", [REAL, NAT_ADD], [REAL, SUM]),
    record("Mechanics.other", "Physlib.Mechanics", [("Mechanics.energy", "Physlib.Mechanics")]),
    record("Alpha.thing", "PhyslibAlpha.Thing", by_value=[REAL]),
    record("QI.state", "QuantumInfo.State", by_type=[MATRIX]),
]


def provenance(**fields: Any) -> dict[str, Any]:
    return {
        "physlibRevision": PHYSLIB,
        "mathlibRevision": MATHLIB,
        "extractorRevision": EXTRACTOR,
        "roots": ["Physlib", "PhyslibAlpha", "QuantumInfo"],
    } | fields


def artifact(
    directory: Path,
    records: Sequence[dict[str, Any] | bytes] = RECORDS,
    *,
    origin: Any = None,
    checksum: bytes | None = None,
) -> Path:
    """An extracted native-full-evidence artifact. A bytes record is written as it is."""
    directory.mkdir(parents=True, exist_ok=True)
    native = b"".join(
        r if isinstance(r, bytes) else json.dumps(r).encode() + b"\n" for r in records
    )
    (directory / "native.jsonl").write_bytes(native)
    line = f"{hashlib.sha256(native).hexdigest()}  native.jsonl\n".encode()
    (directory / "native.sha256").write_bytes(line if checksum is None else checksum)
    document = provenance() if origin is None else origin
    (directory / "provenance.json").write_text(json.dumps(document), encoding="utf-8")
    return directory


def test_the_overlay_counts_who_refers_to_each_mathlib_declaration(tmp_path: Path) -> None:
    overlay = read_native(artifact(tmp_path / "a"), source="physics", library="maths")
    assert (overlay.source, overlay.library) == ("physics", "maths")
    assert (overlay.physlib, overlay.mathlib, overlay.extractor) == (PHYSLIB, MATHLIB, EXTRACTOR)
    native = (tmp_path / "a" / "native.jsonl").read_bytes()
    assert overlay.native_sha256 == hashlib.sha256(native).hexdigest()
    # Only Mathlib counts: Init and Physlib's own declarations are left out.
    assert list(overlay.declarations) == ["Finset.sum", "Matrix", "Real"]
    real = overlay.declarations["Real"]
    assert real.module == "Mathlib.Data.Real.Basic"
    # Referred to by type and value from one Physlib declaration, which counts once.
    assert dict(real.counts) == {"Physlib": (1, 1, 1), "PhyslibAlpha": (1, 0, 1)}
    assert real.total == 2
    assert dict(overlay.declarations["Finset.sum"].counts) == {"Physlib": (1, 0, 1)}
    assert dict(overlay.declarations["Matrix"].counts) == {"QuantumInfo": (1, 1, 0)}


def test_an_overlay_is_written_the_same_way_and_read_back(tmp_path: Path) -> None:
    overlay = read_native(artifact(tmp_path / "a"))
    first, second = tmp_path / "first.json", tmp_path / "second.json"
    save_overlay(overlay, first)
    save_overlay(read_native(tmp_path / "a"), second)
    assert first.read_bytes() == second.read_bytes()
    assert load_overlay(first) == overlay
    assert json.loads(first.read_text(encoding="utf-8")) == overlay_json(overlay)


BAD_ARTIFACTS: list[tuple[str, dict[str, Any], str]] = [
    ("checksum", {"checksum": b"0" * 64 + b"  native.jsonl\n"}, "does not match the SHA-256"),
    ("checksum form", {"checksum": b"nonsense\n"}, "must hold one SHA-256 line"),
    ("provenance object", {"origin": ["list"]}, "provenance.json must be a JSON object"),
    ("revision", {"origin": provenance(physlibRevision="main")}, "physlibRevision must be a full"),
    ("not json", {"records": [b"{not json\n"]}, "line 1 is not JSON"),
    ("not object", {"records": [b"[1, 2]\n"]}, "line 1 must be a JSON object"),
    ("no id", {"records": [record("", "Physlib.X")]}, "line 1: id must be a non-empty string"),
    ("root", {"records": [record("X.y", "Other.X")]}, "Other is not one of Physlib"),
    ("twice", {"records": [record("X", "Physlib.X")] * 2}, "line 2: X is listed twice"),
    (
        "list",
        {"records": [record("X", "Physlib.X") | {"typeReferences": {}}]},
        "typeReferences must be a list",
    ),
    (
        "reference",
        {"records": [record("X", "Physlib.X") | {"valueReferences": ["Real"]}]},
        "each of valueReferences must be an object",
    ),
    (
        "reference module",
        {"records": [record("X", "Physlib.X") | {"typeReferences": [{"id": "Real"}]}]},
        "typeReferences module must be a non-empty string",
    ),
    (
        "two modules",
        {"records": [record("X", "Physlib.X", [REAL], [("Real", "Mathlib.Other")])]},
        "Real is placed in two modules",
    ),
]


@pytest.mark.parametrize(
    ("options", "message"),
    [(options, message) for _, options, message in BAD_ARTIFACTS],
    ids=[name for name, _, _ in BAD_ARTIFACTS],
)
def test_a_bad_artifact_is_refused(tmp_path: Path, options: dict[str, Any], message: str) -> None:
    with pytest.raises(OverlayError, match=message):
        read_native(artifact(tmp_path / "a", **options))


def test_provenance_that_is_not_json_is_refused(tmp_path: Path) -> None:
    directory = artifact(tmp_path / "a")
    (directory / "provenance.json").write_bytes(b"\xff")
    with pytest.raises(OverlayError, match=r"provenance.json is not JSON"):
        read_native(directory)


def test_a_missing_artifact_is_refused(tmp_path: Path) -> None:
    with pytest.raises(OverlayError, match="cannot read"):
        read_native(tmp_path / "nowhere")
    directory = artifact(tmp_path / "a")
    (directory / "native.jsonl").unlink()
    with pytest.raises(OverlayError, match=r"cannot read .*native.jsonl"):
        read_native(directory)


@pytest.mark.parametrize(
    ("limit", "message"),
    [
        ("MAX_NATIVE_BYTES", "native.jsonl is larger than"),
        ("MAX_LINE_BYTES", "native.jsonl line 1 is longer than"),
        ("MAX_SMALL_BYTES", "provenance.json is larger than"),
    ],
)
def test_sizes_are_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str, message: str
) -> None:
    directory = artifact(tmp_path / "a")
    monkeypatch.setattr(overlay_module, limit, 100)
    with pytest.raises(OverlayError, match=message):
        read_native(directory)


def overlay_document(tmp_path: Path, **changes: Any) -> Path:
    document = overlay_json(read_native(artifact(tmp_path / "a"))) | changes
    path = tmp_path / "overlay.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


REAL_ENTRY = {"module": "Mathlib.Data.Real.Basic", "uses": {"Physlib": [1, 1, 1]}}
BAD_OVERLAYS: list[tuple[str, dict[str, Any], str]] = [
    ("kind", {"kind": "other"}, "is not a version 1 overlay"),
    ("version", {"version": 2}, "is not a version 1 overlay"),
    ("extra", {"extra": 1}, "is not an overlay from physrag overlay"),
    ("source", {"source": ""}, "overlay source must be a non-empty string"),
    ("digest", {"native_sha256": "abc"}, "native_sha256 must be a SHA-256"),
    ("revision", {"mathlib": "HEAD"}, "mathlib must be a full commit hash"),
    ("declarations", {"declarations": []}, "declarations must be an object"),
    ("entry", {"declarations": {"Real": {"module": "M"}}}, "must hold exactly module and uses"),
    (
        "no uses",
        {"declarations": {"Real": {"module": "M", "uses": {}}}},
        "needs a module and at least one root's uses",
    ),
    (
        "root",
        {"declarations": {"Real": REAL_ENTRY | {"uses": {"Mathlib": [1, 1, 0]}}}},
        "Mathlib is not one of",
    ),
    (
        "counts",
        {"declarations": {"Real": REAL_ENTRY | {"uses": {"Physlib": [1, 2, 0]}}}},
        "Physlib's uses must be consistent counts",
    ),
    (
        "sum",
        {"declarations": {"Real": REAL_ENTRY | {"uses": {"Physlib": [3, 1, 1]}}}},
        "Physlib's uses must be consistent counts",
    ),
    (
        "booleans",
        {"declarations": {"Real": REAL_ENTRY | {"uses": {"Physlib": [True, True, 0]}}}},
        "Physlib's uses must be consistent counts",
    ),
]


@pytest.mark.parametrize(
    ("changes", "message"),
    [(changes, message) for _, changes, message in BAD_OVERLAYS],
    ids=[name for name, _, _ in BAD_OVERLAYS],
)
def test_a_bad_overlay_is_refused(tmp_path: Path, changes: dict[str, Any], message: str) -> None:
    with pytest.raises(OverlayError, match=message):
        load_overlay(overlay_document(tmp_path, **changes))


def test_an_unreadable_overlay_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(OverlayError, match="cannot read"):
        load_overlay(tmp_path / "missing.json")
    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(OverlayError, match="is not JSON"):
        load_overlay(path)
    monkeypatch.setattr(overlay_module, "MAX_OVERLAY_BYTES", 0)
    with pytest.raises(OverlayError, match="is larger than 0 bytes"):
        load_overlay(path)


def test_an_overlay_that_cannot_be_written_is_reported(tmp_path: Path) -> None:
    overlay = read_native(artifact(tmp_path / "a"))
    with pytest.raises(OverlayError, match="cannot write"):
        save_overlay(overlay, tmp_path / "missing" / "overlay.json")


def test_the_lift_is_bounded_by_the_weight() -> None:
    assert lift(0) == 0.0
    assert lift(1) < lift(2) < lift(USES_CAP) == pytest.approx(WEIGHT)
    assert lift(10 * USES_CAP) == WEIGHT
    assert lift(3) == pytest.approx(WEIGHT * math.log(4) / math.log(1 + USES_CAP))


def test_the_namespace_boost_and_the_prior_add_up() -> None:
    hits = [Hit(0, 0.50), Hit(1, 0.495)]
    names = {0: "A", 1: "B"}.__getitem__
    assert [found.row for found in namespace_first(hits, names, 2)] == [0, 1]
    lifted = namespace_first(hits, names, 2, {1: 0.01})
    # The prior reorders the hits; each keeps its similarity as its score.
    assert [(found.row, found.score) for found in lifted] == [(1, 0.495), (0, 0.50)]


# With an index: the support world's source "example", whose library is also "example".


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return make_world(tmp_path_factory.mktemp("overlay"))


def lookup_of(world: World) -> Lookup:
    registry = load_registry(world.config)
    return Lookup(DenseIndex(world.index), load_order(world.order, registry), registry.sources)


def example_commit(world: World) -> str:
    corpus = DenseIndex(world.index).manifest["corpus"]
    return str(next(c["commit"] for c in corpus if c["source"] == "example"))


def world_overlay(world: World, **changes: Any) -> Overlay:
    fields: dict[str, Any] = {
        "source": "example",
        "library": "example",
        "physlib": example_commit(world),
        "mathlib": MATHLIB,
        "extractor": EXTRACTOR,
        "native_sha256": "d" * 64,
        "declarations": {
            "Mechanics.boost": Uses("Example.Mechanics", {"Physlib": (3, 3, 0)}),
            "Mechanics.inner": Uses("Example.Mechanics", {"QuantumInfo": (100, 0, 100)}),
            "Elsewhere.missing": Uses("Example.Elsewhere", {"Physlib": (1, 1, 0)}),
        },
    }
    return Overlay(**(fields | changes))


def test_the_prior_lifts_the_rows_the_overlay_names(world: World) -> None:
    lookup = lookup_of(world)
    rows = {str(row[4]): i for i, row in enumerate(lookup.index.rows)}
    prior = overlay_prior(world_overlay(world), lookup)
    assert prior == {rows["Mechanics.boost"]: lift(3), rows["Mechanics.inner"]: WEIGHT}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"physlib": "e" * 40}, "describes example at eeeeeeeeeeee, but the index holds it at"),
        ({"source": "absent"}, "holds no source absent"),
        ({"library": "absent"}, "has no library absent"),
    ],
)
def test_an_overlay_that_does_not_fit_the_index_is_refused(
    world: World, changes: dict[str, Any], message: str
) -> None:
    with pytest.raises(OverlayError, match=message):
        overlay_prior(world_overlay(world, **changes), lookup_of(world))


def test_the_lookup_orders_its_candidates_with_the_prior(world: World) -> None:
    lookup = lookup_of(world)
    embedder = tiny_embedder(world.model)

    def find(text: str, prior: dict[int, float] | None = None) -> list[tuple[int, float | None]]:
        answer = lookup.find(
            text,
            mathematics=False,
            embed=lambda query: embedder.embed([query], query=True),
            prior=prior,
        )
        return [(found.row, found.score) for found in answer.groups[0].hits]

    plain = find("Lorentz boost")
    assert len(plain) == 2
    lifted = find("Lorentz boost", {plain[1][0]: 1.0})
    assert lifted == [plain[1], plain[0]]
    # An exact name is answered before any ranking.
    exact = find("Mechanics.boost")
    assert find("Mechanics.boost", {plain[1][0]: 1.0}) == exact


@pytest.fixture
def models(world: World, monkeypatch: pytest.MonkeyPatch) -> Models:
    return Models(world, monkeypatch)


@pytest.mark.usefixtures("models")
def test_the_service_ranks_with_the_overlay_and_describes_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def names(service: LookupService) -> list[str]:
        answer = service.answer("Lorentz boost", mathematics=False, per_library=2)
        return [hit["name"] for hit in answer["groups"][0]["hits"]]

    plain = service_for(world, world.index)
    assert plain.overlay_status() is None
    before = names(plain)
    second = next(i for i, row in enumerate(DenseIndex(world.index).rows) if row[4] == before[1])
    priors: list[Overlay] = []

    def prior(overlay: Overlay, _: Lookup) -> dict[int, float]:
        priors.append(overlay)
        return {second: 1.0}

    monkeypatch.setattr(service_module, "overlay_prior", prior)
    overlay = world_overlay(world)
    registry = load_registry(world.config)
    service = LookupService(
        world.index,
        load_order(world.order, registry),
        registry.sources,
        verify=False,
        threads=None,
        cache_dir=world.root / "cache",
        overlay=overlay,
    )
    assert names(service) == [before[1], before[0]]
    assert priors == [overlay]
    assert service.overlay_status() == overlay_summary(overlay)


def write_queries(world: World) -> Path:
    path = world.root / "overlay-known.yaml"
    query = {
        "id": "boost",
        "query": "Lorentz boost",
        "maths": False,
        "library": "example",
        "answers": ["Mechanics.boost"],
    }
    path.write_text(yaml.safe_dump({"schema_version": 1, "queries": [query]}), encoding="utf-8")
    return path


def run_quality(world: World, overlay: Path, *extra: str) -> tuple[int, str, str]:
    argv = ["quality", "--index", str(world.index), "--config", str(world.config)]
    argv += ["--order", str(world.order), "--queries", str(write_queries(world))]
    args = build_parser().parse_args([*argv, "--overlay", str(overlay), *extra])
    out, err = io.StringIO(), io.StringIO()
    code = quality_command(args, out, err)
    return code, out.getvalue(), err.getvalue()


@pytest.mark.usefixtures("models")
def test_physrag_quality_records_the_overlay_it_ranked_with(world: World, tmp_path: Path) -> None:
    path = tmp_path / "overlay.json"
    save_overlay(world_overlay(world), path)
    code, out, err = run_quality(world, path, "--json")
    assert (code, err) == (0, "")
    report = json.loads(out)
    assert report["overlay"] == overlay_summary(world_overlay(world))
    assert report["queries"][0]["rank"] is not None
    code, text, _ = run_quality(world, path)
    commit = example_commit(world)[:12]
    assert code == 0
    assert f"Mathlib that Physlib {commit} uses lifted by up to {WEIGHT}: 3 declarations." in text


@pytest.mark.usefixtures("models")
def test_physrag_quality_refuses_an_overlay_that_does_not_fit(world: World, tmp_path: Path) -> None:
    stale = tmp_path / "stale.json"
    save_overlay(world_overlay(world, physlib="e" * 40), stale)
    code, out, err = run_quality(world, stale)
    assert (code, out) == (1, "")
    assert err.startswith("error: the overlay describes example at eeeeeeeeeeee")
    broken = tmp_path / "broken.json"
    broken.write_text("[]", encoding="utf-8")
    code, _, err = run_quality(world, broken)
    assert code == 1
    assert "is not an overlay from physrag overlay" in err


def test_a_report_without_an_overlay_says_nothing_of_one(world: World) -> None:
    known = load_known_answers(
        write_queries(world), load_order(world.order, load_registry(world.config))
    )
    report = report_json([], {"digest": "d", "model": "m", "count": 1, "sample": None})
    assert report["overlay"] is None
    out = io.StringIO()
    render(report, known, out)
    assert "lifted" not in out.getvalue()


def test_physrag_overlay_writes_the_overlay(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = artifact(tmp_path / "a")
    out_path = tmp_path / "overlay.json"
    argv = ["overlay", "--native", str(directory), "--out", str(out_path)]
    assert main([*argv, "--source", "physics", "--library", "maths"]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith(
        f"3 Mathlib declarations referred to by Physlib {PHYSLIB[:12]}, built against "
        f"Mathlib {MATHLIB[:12]}:\n  Physlib: 2\n  PhyslibAlpha: 1\n  QuantumInfo: 1\n"
    )
    overlay = load_overlay(out_path)
    assert (overlay.source, overlay.library) == ("physics", "maths")
    defaults = build_parser().parse_args(argv)
    assert (defaults.source, defaults.library) == ("physlib", "mathlib")


def test_physrag_overlay_reports_a_bad_artifact(tmp_path: Path) -> None:
    directory = artifact(tmp_path / "a", checksum=b"bad\n")
    args = build_parser().parse_args(
        ["overlay", "--native", str(directory), "--out", str(tmp_path / "o.json")]
    )
    out, err = io.StringIO(), io.StringIO()
    assert overlay_command(args, out, err) == 1
    assert out.getvalue() == ""
    assert err.getvalue() == "error: native.sha256 must hold one SHA-256 line for native.jsonl\n"
    assert not (tmp_path / "o.json").exists()
