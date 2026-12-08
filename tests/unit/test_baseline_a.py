from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from physrag.benchmark import lean_files
from physrag.benchmark.baseline_a import (
    MAX_TERMS,
    BaselineError,
    Declaration,
    declarations,
    run_baseline_a,
    terms,
)
from physrag.benchmark.common import excluded, root_module
from physrag.benchmark.queries import QuerySet, parse_query_set
from physrag.registry.loader import parse_registry
from physrag.registry.models import Source
from physrag.registry.urls import comparable_url
from physrag.resolve.git import RemoteCache
from support.benchmark import registry_document, source_entry
from support.git_remote import LocalRemote

EXAMPLE_URL = "https://github.com/example/Example.git"
SECOND_URL = "https://github.com/example/Second.git"

ROOT_FILE = "import Example.A\n-- The Poisson bracket, before any declaration.\n"
REALS = "\N{DOUBLE-STRUCK CAPITAL R}"
RIGHT_TO_LEFT_OVERRIDE = "\N{RIGHT-TO-LEFT OVERRIDE}"
EXAMPLE_A = f"""\
/-!
# Poisson brackets
-/
namespace Mechanics

/-- The Poisson bracket of two observables. -/
@[simp]
def poissonBracket (f g : Nat) : Nat := f + g

theorem poissonBracket_comm (f g : Nat) : poissonBracket f g = poissonBracket g f := by
  simp [poissonBracket, Nat.add_comm]

/-- A Hilbert space inner product, ⟪x, y⟫ over {REALS}. -/
theorem inner_self (x : {REALS}) : True := trivial

end Mechanics
"""
SECOND_A = """\
/-- The Poisson bracket of two observables. -/
def poissonBracket (f g : Nat) : Nat := f + g
"""
BIDI_PATH = f"Example/Evil{RIGHT_TO_LEFT_OVERRIDE}neal.lean"
MAX_FILE_BYTES = 2000


# --- terms -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("What is the Poisson bracket?", ["poisson", "bracket"]),
        ("the of and", []),
        (f"Lean's x y {REALS} → ∑ {REALS}", ["lean's", REALS, "→", "∑"]),
        ("'quoted' words", ["quoted", "words"]),
        # Unicode case folding: the sharp s folds to "ss", so the two spellings are one term.
        ("STRASSE Straße", ["strasse"]),
        ("Real.sqrt", ["real", "sqrt"]),
    ],
)
def test_terms(text: str, expected: list[str]) -> None:
    assert terms(text) == expected


def test_terms_are_capped() -> None:
    words = [f"w{index}" for index in range(MAX_TERMS + 4)]
    assert terms(" ".join(words)) == words[:MAX_TERMS]


# --- declarations ------------------------------------------------------------------------

LEAN = """\
import Mathlib
/-! Module doc mentioning theorem fake -/
namespace A.B
noncomputable section
variable (x : Nat)
/-- Doc
  over two lines. -/
@[simp]
theorem one : True := trivial
end
mutual
def even : Nat → Bool
  | _ => true
end
-- theorem commented /- not a comment opening
/- theorem hidden : True
   /- nested -/ still -- hidden
-/
instance : Inhabited Nat := ⟨0⟩
private noncomputable def _root_.top : Nat := 0
end A.B
class inductive Shape
end
end
@[simp] lemma two : True := trivial
/-- orphan -/
open Nat
theorem three : True := trivial
/- a comment
-/ /-- doc after a comment -/
structure Point where
"""


def test_declarations_follow_scopes_and_comments() -> None:
    assert declarations(LEAN) == [
        Declaration(start=5, line=9, kind="theorem", name="A.B.one"),
        Declaration(start=11, line=12, kind="def", name="A.B.even"),
        Declaration(start=18, line=19, kind="instance", name=""),
        Declaration(start=19, line=20, kind="def", name="top"),
        Declaration(start=21, line=22, kind="class inductive", name="Shape"),
        Declaration(start=24, line=25, kind="lemma", name="two"),
        Declaration(start=27, line=28, kind="theorem", name="three"),
        Declaration(start=29, line=31, kind="structure", name="Point"),
    ]


def test_a_stray_comment_close_is_ignored() -> None:
    assert [d.name for d in declarations("def a := 1 -/\n/-- doc -/\ndef b := 2\n")] == ["a", "b"]
    assert declarations("def a := 1 -/\n/-- doc -/\ndef b := 2\n")[1].start == 1


def test_upstream_names_are_cleaned() -> None:
    (found,) = declarations(f"theorem bad{RIGHT_TO_LEFT_OVERRIDE}name : True := trivial\n")
    assert found.name == "bad name"


# --- runs --------------------------------------------------------------------------------


class Corpus:
    """Two sources: ``example``, whose tree has every kind of file the reader must skip, and
    ``second``, which repeats one of example's declarations to show the tie-break."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.example = LocalRemote(root / "example")
        self.first = self.example.commit({"Example.lean": ROOT_FILE}, "initial")
        self.example.commit(
            {
                "Example/A.lean": EXAMPLE_A,
                "Example/Big.lean": "-- " + "x" * MAX_FILE_BYTES + "\n",
                "Example/Latin1.lean": b"-- caf\xe9\n",
                BIDI_PATH: SECOND_A,
                "Other/X.lean": SECOND_A,
                "README.md": "Poisson bracket\n",
            },
            "add files",
        )
        self.head = self.example.symlink("Example/Link.lean", "Example/A.lean")
        self.second = LocalRemote(root / "second")
        self.second.commit({"Second/A.lean": SECOND_A}, "initial")

    def cache(self, name: str = "snapshots") -> RemoteCache:
        url_map = {
            comparable_url(EXAMPLE_URL): self.example.url,
            comparable_url(SECOND_URL): self.second.url,
        }
        return RemoteCache(self.root / name, protocols=("file",), url_map=url_map, partial=False)

    @property
    def sources(self) -> tuple[Source, ...]:
        document = registry_document(
            source_entry("example", EXAMPLE_URL, "Example"),
            source_entry("second", SECOND_URL, "Second"),
        )
        return parse_registry(yaml.safe_dump(document)).sources


@pytest.fixture(scope="module")
def corpus(tmp_path_factory: pytest.TempPathFactory) -> Corpus:
    return Corpus(tmp_path_factory.mktemp("baseline"))


def query_set(*queries: dict[str, Any]) -> QuerySet:
    document = {
        "schema_version": 1,
        "id": "unit",
        "purpose": "smoke",
        "queries": [
            {"id": f"q{index}", "origin": "unit test", **query}
            for index, query in enumerate(queries, start=1)
        ],
    }
    return parse_query_set(yaml.safe_dump(document, allow_unicode=True))


QUERIES = query_set(
    {"text": "Poisson bracket"},
    {"text": f"inner product {REALS}"},
    {"text": "the of and"},
    {"text": "Poisson bracket", "sources": ["second"]},
)


def run(corpus: Corpus, queries: QuerySet = QUERIES, **kwargs: Any) -> dict[str, Any]:
    kwargs.setdefault("max_file_bytes", MAX_FILE_BYTES)
    return run_baseline_a(queries, corpus.sources, corpus.cache(), **kwargs)


def hits(report: dict[str, Any], query: str) -> list[tuple[str, str, int]]:
    (result,) = [result for result in report["results"] if result["query"] == query]
    return [(hit["source"], hit["name"], hit["matches"]) for hit in result["hits"]]


@pytest.fixture(scope="module")
def report(corpus: Corpus) -> dict[str, Any]:
    return run(corpus)


def test_declarations_are_found_and_ranked(report: dict[str, Any]) -> None:
    # More matches first; on a tie, the source listed first in the registry.
    assert hits(report, "q1") == [
        ("example", "Mechanics.poissonBracket_comm", 8),
        ("example", "Mechanics.poissonBracket", 4),
        ("second", "poissonBracket", 4),
    ]
    (first, *_) = report["results"][0]["hits"]
    assert first == {
        "rank": 1,
        "source": "example",
        "path": "Example/A.lean",
        "line": 10,
        "kind": "theorem",
        "name": "Mechanics.poissonBracket_comm",
        "terms": 2,
        "in_name": 2,
        "matches": 8,
    }
    # A non-ASCII symbol is a term of its own; the doc comment belongs to its declaration.
    assert report["results"][1]["terms"] == ["inner", "product", REALS]
    assert hits(report, "q2") == [("example", "Mechanics.inner_self", 5)]
    assert report["results"][1]["hits"][0]["terms"] == 3


def test_queries_without_terms_or_outside_their_sources_find_nothing_there(
    report: dict[str, Any],
) -> None:
    assert report["results"][2] == {"query": "q3", "terms": [], "hits": []}
    assert hits(report, "q4") == [("second", "poissonBracket", 4)]


def test_the_corpus_records_what_was_read_and_skipped(
    corpus: Corpus, report: dict[str, Any]
) -> None:
    example, second = report["corpus"]
    assert example["commit"] == corpus.head
    assert example["url"] == EXAMPLE_URL
    assert example["roots"] == ["Example"]
    assert example["exclude"] == []
    assert example["files"] == 2
    assert example["bytes"] == len(ROOT_FILE.encode()) + len(EXAMPLE_A.encode())
    assert example["declarations"] == 3
    assert example["skipped"] == [
        {"path": "Example/Big.lean", "reason": f"larger than {MAX_FILE_BYTES} bytes"},
        {"path": "Example/Evil neal.lean", "reason": "its path has unprintable characters"},
        {"path": "Example/Link.lean", "reason": "not a regular file; links are never followed"},
        {"path": "Example/Latin1.lean", "reason": "not valid UTF-8"},
    ]
    assert (second["files"], second["declarations"], second["skipped"]) == (1, 1, [])


def test_the_report_states_its_inputs(report: dict[str, Any]) -> None:
    assert report["baseline"] == {"id": "A", "name": "grep-and-read", "version": 1}
    assert report["parameters"]["k"] == 20
    assert report["parameters"]["max_file_bytes"] == MAX_FILE_BYTES
    assert report["queries"] == {
        "id": "unit",
        "purpose": "smoke",
        "split": None,
        "digest": QUERIES.digest,
        "count": 4,
    }
    assert set(report["measurements"]) == {"load_seconds", "search_seconds", "python", "platform"}
    assert report["digest"].startswith("sha256:")


def test_a_rerun_reproduces_the_digest(corpus: Corpus, report: dict[str, Any]) -> None:
    again = run_baseline_a(
        QUERIES,
        corpus.sources,
        corpus.cache("fresh"),
        commits={"example": corpus.head},
        max_file_bytes=MAX_FILE_BYTES,
    )
    assert again["digest"] == report["digest"]
    assert {key: value for key, value in again.items() if key != "measurements"} == {
        key: value for key, value in report.items() if key != "measurements"
    }


def test_small_read_batches_change_nothing(
    corpus: Corpus, report: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lean_files, "READ_BATCH_BYTES", 1)
    assert run(corpus)["digest"] == report["digest"]
    assert list(lean_files._batches([], 1)) == []


def test_pins_choose_the_commit(corpus: Corpus, report: dict[str, Any]) -> None:
    pinned = run(corpus, commits={"example": corpus.first})
    assert pinned["corpus"][0]["commit"] == corpus.first
    assert pinned["corpus"][0]["files"] == 1
    assert hits(pinned, "q1") == [("second", "poissonBracket", 4)]
    assert pinned["digest"] != report["digest"]


def test_k_keeps_the_best(corpus: Corpus) -> None:
    assert hits(run(corpus, k=1), "q1") == [("example", "Mechanics.poissonBracket_comm", 8)]


def test_source_order_breaks_ties(corpus: Corpus) -> None:
    reordered = run_baseline_a(
        QUERIES, corpus.sources[::-1], corpus.cache(), max_file_bytes=MAX_FILE_BYTES
    )
    assert hits(reordered, "q1")[1:] == [
        ("second", "poissonBracket", 4),
        ("example", "Mechanics.poissonBracket", 4),
    ]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"k": 0}, "k must be between 1 and 1000"),
        ({"k": 1001}, "k must be between 1 and 1000"),
        ({"commits": {"absent": "0" * 40}}, "pins name sources that are not searched"),
        ({"max_source_bytes": 10}, "example: [0-9]+ bytes of Lean files under the roots"),
    ],
)
def test_runs_that_cannot_proceed_are_refused(
    corpus: Corpus, kwargs: dict[str, Any], message: str
) -> None:
    with pytest.raises(BaselineError, match=message):
        run(corpus, **kwargs)


def test_roots_cover_their_files_except_the_excluded_modules() -> None:
    entry = source_entry(
        "example", EXAMPLE_URL, "Example", subdirectory="lean", exclude=["Example.Old"]
    )
    (source,) = parse_registry(yaml.safe_dump(registry_document(entry))).sources
    assert root_module(source, "lean/Example.lean") == "Example"
    assert root_module(source, "lean/Example/New.lean") == "Example"
    assert root_module(source, "lean/Example/Older.lean") == "Example"
    for outside in ("lean/Example/Old.lean", "lean/Example/Old/Deep.lean", "Example/New.lean"):
        assert root_module(source, outside) is None
    assert root_module(source, "lean/Example/New.md") is None
    assert excluded(source, "lean/Example/Old.lean")
    assert excluded(source, "lean/Example/Old/Deep.lean")
    assert not excluded(source, "lean/Example/Older.lean")
    assert not excluded(source, "Example/Old.lean")
