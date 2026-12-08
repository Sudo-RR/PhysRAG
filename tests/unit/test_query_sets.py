"""physrag quality-sets: known-answer files built from Mathlib's lists and Physlib's API maps."""

from __future__ import annotations

import io
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

import physrag.lookup
from physrag.api.cli import build_parser, main, quality_sets_command
from physrag.dense.index import build
from physrag.lookup import sets
from physrag.lookup.order import Library, LibraryRoot, LookupOrder, load_order
from physrag.lookup.quality import KnownAnswer, load_known_answers, parse_known_answers
from physrag.lookup.sets import (
    Holdings,
    QuerySet,
    SetsFailed,
    _ident,
    _Upstream,
    add,
    api_map,
    build_query_sets,
    held_out,
    holdings,
    mathlib_list,
    mathlib_topics,
    render,
)
from physrag.registry.loader import load_registry
from physrag.registry.urls import comparable_url
from physrag.resolve.git import RemoteCache
from support.benchmark import registry_document, source_entry
from support.dense import tiny_embedder, write_model_files
from support.git_remote import LocalRemote

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMITTED = REPO_ROOT / "benchmarks" / "query-sets"
MATHLIB_URL = "https://github.com/example/mathlib4.git"
PHYSLIB_URL = "https://github.com/example/physlib.git"
ORDER = {
    "schema_version": 1,
    "libraries": [
        {"id": "physlib", "name": "Physlib", "roots": [{"source": "physlib", "module": "Physlib"}]},
        {
            "id": "physlib-alpha",
            "name": "Physlib Alpha",
            "roots": [{"source": "physlib", "module": "PhyslibAlpha"}],
        },
        {"id": "mathlib", "name": "Mathlib", "roots": [{"source": "mathlib", "module": "Mathlib"}]},
    ],
    "mathematics_first": "mathlib",
    "per_library": 5,
}
BASIC = """\
namespace Nat

theorem exists_infinite_primes : True := trivial

end Nat

theorem add_pow : True := trivial

def Module : Type := Nat
"""
HUNDRED = """\
# Comments stay comments.
1:
  title  : The Infinitude of Primes
  decl   : Nat.exists_infinite_primes
2:
  title  : Binomial Theorem
  decls  :
    - add_pow
    - add_pow
    - missing_name
3:
  title  : Unformalised
4: just text
5:
  title  : Gone
  decl   : not_in_index
"""
THOUSAND = "Q26708:\n  title: Binomial theorem\n  decl: add_pow\n"
UNDERGRAD = """\
Linear algebra:
  Fundamentals:
    vector space: 'Module'
    unknown:
  Other:
    both: ['add_pow', 'Module']
"""
OVERVIEW = "Numbers:\n  binomial: 'add_pow'\n"
MECHANICS = """\
namespace Mechanics

def poissonBracket (f g : Nat) : Nat := f + g

def boost (v : Nat) : Nat := v

def xboost (v : Nat) : Nat := v

theorem boost_comm : True := trivial

end Mechanics
"""
WAVES = "theorem Waves.speed : True := trivial\n"
API_MAP = """\
# Mechanics

## Abstract (Alpha)

Nothing here is read. [1]

## Content (Alpha)

### Brackets

The Poisson bracket of two observables is bilinear. [1] A Lorentz boost {2} preserves
the interval. [2][3]
Too short. [1]
This passage cites a reference that is not listed. [9]
Waves travel at a fixed speed. [4]
The Poisson bracket of two observables is bilinear. [5]

## Lean References

1. Physlib/Mechanics.lean — `poissonBracket`,
   `boost`
2. Physlib/Mechanics.lean — `boost_comm`

   `ignored_after_a_blank_line`
3. PhyslibAlpha/Waves.lean — `speed`
4. Physlib/Missing.lean — `nothing`
5. Physlib/Mechanics.lean — `boost_comm`
"""
HIDDEN_MAP = "## Content\n\nA passage in a hidden folder is never read. [1]\n"


@dataclass
class Upstreams:
    root: Path
    mathlib: LocalRemote
    physlib: LocalRemote
    config: Path
    order: Path
    index: Path
    sample: Path

    @property
    def url_map(self) -> dict[str, str]:
        return {
            comparable_url(MATHLIB_URL): self.mathlib.url,
            comparable_url(PHYSLIB_URL): self.physlib.url,
        }

    def cache(self) -> RemoteCache:
        return RemoteCache(
            self.root / "cache" / "snapshots",
            protocols=("file",),
            url_map=self.url_map,
            partial=False,
        )

    def lookup_order(self) -> LookupOrder:
        return load_order(self.order, load_registry(self.config))

    def arguments(self, out: Path, *extra: str) -> list[str]:
        return [
            "quality-sets",
            "--index",
            str(self.index),
            "--out",
            str(out),
            "--order",
            str(self.order),
            "--config",
            str(self.config),
            "--cache-dir",
            str(self.root / "cache"),
            *extra,
        ]


@pytest.fixture(scope="module")
def upstreams(tmp_path_factory: pytest.TempPathFactory) -> Upstreams:
    root = tmp_path_factory.mktemp("query-sets")
    mathlib = LocalRemote(root / "mathlib")
    mathlib.commit(
        {
            "Mathlib/Basic.lean": BASIC,
            "docs/100.yaml": HUNDRED,
            "docs/1000.yaml": THOUSAND,
            "docs/undergrad.yaml": UNDERGRAD,
            "docs/overview.yaml": OVERVIEW,
            "docs/latin1.yaml": b"caf\xe9: x\n",
        }
    )
    physlib = LocalRemote(root / "physlib")
    physlib.commit(
        {
            "Physlib/Mechanics.lean": MECHANICS,
            "PhyslibAlpha/Waves.lean": WAVES,
            "Physlib/Mechanics/API-map.md": API_MAP,
            ".agents/skills/maps/API-map.md": HIDDEN_MAP,
            "Physlib/Mechanics/Not-an-API-map.md": HIDDEN_MAP,
        }
    )
    physlib_entry = source_entry("physlib", PHYSLIB_URL, "Physlib")
    physlib_entry["roots"].append({"module": "PhyslibAlpha", "tier": "alpha"})
    config = root / "sources.yaml"
    config.write_text(
        yaml.safe_dump(
            registry_document(source_entry("mathlib", MATHLIB_URL, "Mathlib"), physlib_entry)
        ),
        encoding="utf-8",
    )
    order = root / "lookup.yaml"
    order.write_text(yaml.safe_dump(ORDER), encoding="utf-8")
    world = Upstreams(root, mathlib, physlib, config, order, root / "index", root / "sample")
    registry = load_registry(config)
    embedder = tiny_embedder(write_model_files(root / "pinned"))
    build(embedder, registry.sources, world.cache(), world.index)
    build(embedder, registry.sources, world.cache(), world.sample, sample=1)
    return world


def run(upstreams: Upstreams, out: Path, *extra: str) -> tuple[int, str]:
    shown = io.StringIO()
    args = build_parser().parse_args(upstreams.arguments(out, *extra))
    status = quality_sets_command(args, shown, protocols=("file",), url_map=upstreams.url_map)
    return status, shown.getvalue()


# The whole command


def test_the_sets_are_built_from_the_indexs_commits(upstreams: Upstreams, tmp_path: Path) -> None:
    out = tmp_path / "sets"
    status, shown = run(upstreams, out)
    assert status == 0, shown
    assert shown.splitlines() == [
        "mathlib-100: 2 queries; left out or changed: 1 no answer in the index, "
        "1 no declaration listed, 1 not a theorem with a title",
        "mathlib-1000: 1 queries",
        "mathlib-undergrad: 2 queries; left out or changed: 1 no declaration listed",
        "mathlib-overview: 1 queries",
        "physlib-api-maps: 2 queries; left out or changed: 1 answers in a second library dropped, "
        "1 cites no Lean reference, 1 found again, answers joined, 1 no answer in the index, "
        "1 passage too short",
        f"Wrote 5 file(s) to {out.as_posix()}.",
    ]
    order = upstreams.lookup_order()
    loaded = {path.name: load_known_answers(path, order) for path in sorted(out.iterdir())}
    assert [(q.query, q.answers) for q in loaded["mathlib-100.yaml"]] == [
        ("The Infinitude of Primes", ("Nat.exists_infinite_primes",)),
        ("Binomial Theorem", ("add_pow",)),
    ]
    assert [(q.query, q.answers) for q in loaded["mathlib-undergrad.yaml"]] == [
        ("vector space", ("Module",)),
        ("both", ("add_pow", "Module")),
    ]
    assert [(q.query, q.library, q.answers) for q in loaded["physlib-api-maps.yaml"]] == [
        (
            "The Poisson bracket of two observables is bilinear.",
            "physlib",
            ("Mechanics.poissonBracket", "Mechanics.boost", "Mechanics.boost_comm"),
        ),
        ("A Lorentz boost preserves the interval.", "physlib", ("Mechanics.boost_comm",)),
    ]
    assert all(q.maths for name, file in loaded.items() if name.startswith("mathlib") for q in file)
    assert not any(q.maths for q in loaded["physlib-api-maps.yaml"])
    header = (out / "mathlib-100.yaml").read_text(encoding="utf-8").split("\n\n")[0]
    commit = upstreams.mathlib.head()
    assert f"# Read from docs/100.yaml in {MATHLIB_URL}\n# at commit {commit}." in header
    assert "under\n# Apache-2.0." in header
    assert "# 2 queries;" in header
    assert "# Left out or changed: 1 no answer in the index" in header


def test_building_again_gives_the_same_bytes(upstreams: Upstreams, tmp_path: Path) -> None:
    assert run(upstreams, tmp_path / "a")[0] == 0
    assert run(upstreams, tmp_path / "b")[0] == 0
    for path in sorted((tmp_path / "a").iterdir()):
        assert path.read_bytes() == (tmp_path / "b" / path.name).read_bytes()
        assert b"\r" not in path.read_bytes()


def test_main_runs_the_command(
    upstreams: Upstreams, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sets, "RemoteCache", lambda *_, **__: upstreams.cache())
    assert main(upstreams.arguments(tmp_path / "sets")) == 0
    assert len(list((tmp_path / "sets").iterdir())) == 5


def test_a_sample_index_is_refused(upstreams: Upstreams, tmp_path: Path) -> None:
    upstreams_sample = Upstreams(**{**upstreams.__dict__, "index": upstreams.sample})
    status, shown = run(upstreams_sample, tmp_path / "sets")
    assert (status, shown) == (
        1,
        "error: the index holds only a sample; build the sets from a full index\n",
    )
    assert not (tmp_path / "sets").exists()


def test_a_missing_index_is_reported(upstreams: Upstreams, tmp_path: Path) -> None:
    missing = Upstreams(**{**upstreams.__dict__, "index": tmp_path / "nowhere"})
    status, shown = run(missing, tmp_path / "sets")
    assert status == 1
    assert shown.startswith("error: ")


def test_each_source_must_be_in_the_index_and_registry(
    upstreams: Upstreams, tmp_path: Path
) -> None:
    registry = load_registry(upstreams.config)
    shown = io.StringIO()
    status = build_query_sets(
        upstreams.index,
        tmp_path / "sets",
        order=upstreams.lookup_order(),
        sources=[s for s in registry.sources if s.id == "mathlib"],
        cache_dir=upstreams.root / "cache",
        out=shown,
        protocols=("file",),
        url_map=upstreams.url_map,
    )
    assert (status, shown.getvalue()) == (1, "error: the index has no physlib declarations\n")


def test_the_order_must_have_a_library_for_mathlib(upstreams: Upstreams, tmp_path: Path) -> None:
    order = LookupOrder(
        libraries=(Library("physlib", "Physlib", (LibraryRoot("physlib", "Physlib"),)),),
        mathematics_first="physlib",
        per_library=5,
    )
    shown = io.StringIO()
    status = build_query_sets(
        upstreams.index,
        tmp_path / "sets",
        order=order,
        sources=load_registry(upstreams.config).sources,
        cache_dir=upstreams.root / "cache",
        out=shown,
    )
    assert (status, shown.getvalue()) == (
        1,
        "error: the lookup order has no library for the Mathlib root\n",
    )


def test_a_git_failure_is_reported(upstreams: Upstreams, tmp_path: Path) -> None:
    shown = io.StringIO()
    status = build_query_sets(
        upstreams.index,
        tmp_path / "sets",
        order=upstreams.lookup_order(),
        sources=load_registry(upstreams.config).sources,
        cache_dir=tmp_path / "cache",
        out=shown,
        protocols=("file",),
        url_map={comparable_url(MATHLIB_URL): (tmp_path / "gone").as_uri()},
    )
    assert status == 1
    assert shown.getvalue().startswith("error: ")


def test_an_unwritable_folder_is_reported(upstreams: Upstreams, tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("in the way", encoding="utf-8")
    status, shown = run(upstreams, blocked)
    assert status == 1
    assert shown.splitlines()[-1].startswith("error: cannot write the sets: ")


def test_registry_and_order_problems_are_listed(upstreams: Upstreams, tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("schema_version: 99\n", encoding="utf-8")
    status, shown = run(upstreams, tmp_path / "sets", "--config", str(bad))
    assert status == 1
    assert shown.startswith(f"{bad.as_posix()}: invalid\n")
    status, shown = run(upstreams, tmp_path / "sets", "--order", str(bad))
    assert status == 1
    assert shown.startswith(f"{bad.as_posix()}: invalid\n")


def test_quality_sets_needs_the_dense_extra(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delattr(physrag.lookup, "sets", raising=False)
    monkeypatch.setitem(sys.modules, "physrag.lookup.sets", None)
    assert main(["quality-sets", "--index", "x"]) == 2
    assert capsys.readouterr().out == (
        "physrag quality-sets needs the dense extra; physrag.lookup.sets is missing. "
        "Install it with: uv sync --extra dense\n"
    )


# Reading upstream files


def upstream(upstreams: Upstreams, source_id: str) -> _Upstream:
    registry = load_registry(upstreams.config)
    source = next(s for s in registry.sources if s.id == source_id)
    remote = upstreams.mathlib if source_id == "mathlib" else upstreams.physlib
    repository = upstreams.cache().repository(source.url)
    repository.fetch_commit(remote.head())
    return _Upstream(source, repository, remote.head())


def test_a_missing_or_undecodable_file_fails(upstreams: Upstreams) -> None:
    mathlib = upstream(upstreams, "mathlib")
    with pytest.raises(SetsFailed, match=r"^mathlib@[0-9a-f]{12} has no docs/nowhere.yaml$"):
        mathlib.read("docs/nowhere.yaml")
    with pytest.raises(SetsFailed, match=r"^mathlib:docs/latin1.yaml is not valid UTF-8$"):
        mathlib.read("docs/latin1.yaml")


def test_api_maps_are_found_outside_hidden_folders(
    upstreams: Upstreams, monkeypatch: pytest.MonkeyPatch
) -> None:
    physlib = upstream(upstreams, "physlib")
    assert physlib.api_maps() == ["Physlib/Mechanics/API-map.md"]
    monkeypatch.setattr(sets, "MAX_API_MAPS", 0)
    with pytest.raises(SetsFailed, match=r"^1 API maps; the limit is 0$"):
        physlib.api_maps()


# The parts


def test_holdings_follow_the_lookup_order(upstreams: Upstreams) -> None:
    registry = load_registry(upstreams.config)
    rows = [
        ["mathlib", "Mathlib/A.lean", 1, "theorem", "a"],
        ["physlib", "PhyslibAlpha/B.lean", 1, "theorem", "b"],
        ["physlib", "PhyslibAlpha/B.lean", 2, "theorem", "c"],
        ["physlib", "Other/C.lean", 1, "theorem", "outside_every_root"],
        ["unknown", "Mathlib/D.lean", 1, "theorem", "unknown_source"],
    ]
    held = holdings(rows, upstreams.lookup_order(), registry.sources)
    assert held == Holdings(
        names={"mathlib": frozenset({"a"}), "physlib-alpha": frozenset({"b", "c"})},
        files={
            ("mathlib", "Mathlib/A.lean"): ("mathlib", ("a",)),
            ("physlib", "PhyslibAlpha/B.lean"): ("physlib-alpha", ("b", "c")),
        },
    )


@pytest.mark.parametrize(
    ("prefix", "words", "expected"),
    [
        ("m100", "Pythagorean Theorem", "m100-pythagorean-theorem-"),
        ("api", "∑∏", "api-"),
        ("over", "a" * 100, "over-" + "a" * 47 + "-"),
    ],
)
def test_ids_are_a_slug_and_a_digest(prefix: str, words: str, expected: str) -> None:
    ident = _ident(prefix, words, "key")
    assert ident.startswith(expected)
    assert len(ident) == len(expected) + 10
    assert len(ident) <= 63
    assert _ident(prefix, words, "other key") != ident


def test_held_out_is_the_rule_of_the_known_answers() -> None:
    for ident in ("a", "b", "c", "m100-x-0123456789", "api-y-9876543210"):
        assert held_out(ident) is KnownAnswer(ident, "q", False, "physlib", ("x",)).held_out


def test_a_query_keeps_usable_answers_in_one_library() -> None:
    found = QuerySet("test")
    add(found, "q", " two\n words ", maths=False, answers=[("physlib", "x" * 301)])
    add(found, "q", "two words", maths=False, answers=[("physlib", "a"), ("mathlib", "b")])
    add(found, "q", "two words", maths=False, answers=[("mathlib", "c"), ("physlib", "a")])
    add(found, "r", "bell\x07", maths=False, answers=[("physlib", "a")])
    add(found, "s", "x" * 1001, maths=False, answers=[("physlib", "a")])
    many = [("mathlib", f"n{number}") for number in range(25)]
    add(found, "t", "many", maths=True, answers=many)
    assert found.queries == {
        "q": KnownAnswer("q", "two words", False, "physlib", ("a",)),
        "t": KnownAnswer("t", "many", True, "mathlib", tuple(f"n{n}" for n in range(20))),
    }
    assert found.left_out == {
        "no answer in the index": 1,
        "answers in a second library dropped": 2,
        "found again, answers joined": 1,
        "has a control character": 1,
        "longer than 1000 characters": 1,
        "answers cut to 20": 1,
    }


def test_lists_must_be_mappings_of_valid_yaml() -> None:
    held = frozenset({"a"})
    found = QuerySet("x")
    with pytest.raises(SetsFailed, match=r"^docs/x.yaml: line \d+, column \d+: invalid YAML: "):
        mathlib_list("a: [b\n", found, prefix="m", library="m", held=held, what="docs/x.yaml")
    with pytest.raises(SetsFailed, match=r"^docs/x.yaml: not a mapping$"):
        mathlib_topics("- a\n", found, prefix="t", library="m", held=held, what="docs/x.yaml")


def test_topics_are_read_in_document_order() -> None:
    found = QuerySet("topics")
    text = "B:\n  z: a\n  y: [a, '', 3]\nA:\n  x: a\n  w: {}\n"
    mathlib_topics(text, found, prefix="t", library="m", held=frozenset({"a"}), what="t")
    assert [query.query for query in found.queries.values()] == ["z", "y", "x"]


def test_api_maps_need_content_and_references() -> None:
    found = QuerySet("maps")
    holdings_ = Holdings(names={}, files={})
    api_map("No sections at all. [1]\n", found, path="A/API-map.md", source="p", held=holdings_)
    assert not found.queries
    assert not found.left_out


def test_rendering_splits_large_sets(monkeypatch: pytest.MonkeyPatch) -> None:
    found = QuerySet("big")
    for number in range(3):
        add(found, f"q{number}", f"query {number}", maths=True, answers=[("mathlib", "a")])
    monkeypatch.setattr(sets, "MAX_QUERIES", 2)
    files = render(found, ["first line", "", "last line "])
    assert [name for name, _ in files] == ["big-1.yaml", "big-2.yaml"]
    first = files[0][1].decode("utf-8")
    assert first.startswith("# first line\n#\n# last line\n\nschema_version: 1\n")
    assert [q.id for q in parse_known_answers(first, order_with_mathlib())] == ["q0", "q1"]
    assert render(QuerySet("empty"), ["header"]) == []


def order_with_mathlib() -> LookupOrder:
    return LookupOrder(
        libraries=(Library("mathlib", "Mathlib", (LibraryRoot("mathlib", "Mathlib"),)),),
        mathematics_first="mathlib",
        per_library=5,
    )


# The committed files


def test_committed_sets_are_valid_and_about_half_held_out() -> None:
    order = load_order(
        REPO_ROOT / "config" / "lookup.yaml", load_registry(REPO_ROOT / "config" / "sources.yaml")
    )
    files = sorted(COMMITTED.glob("*.yaml"))
    assert [path.name for path in files] == [
        "mathlib-100.yaml",
        "mathlib-1000.yaml",
        "mathlib-overview.yaml",
        "mathlib-undergrad.yaml",
        "physlib-api-maps.yaml",
    ]
    queries = [query for path in files for query in load_known_answers(path, order)]
    assert len(queries) > 1500
    assert len({query.id for query in queries}) == len(queries)
    assert 0.4 < sum(query.held_out for query in queries) / len(queries) < 0.6
    for path in files:
        assert path.read_text(encoding="utf-8").startswith(
            '# Known-answer queries for `physrag quality` (docs/lookup.md, "Query sets"), built\n'
        )
