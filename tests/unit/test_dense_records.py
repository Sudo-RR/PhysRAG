from __future__ import annotations

import pytest
import yaml

from physrag.dense.records import (
    MAX_STATEMENT_CHARS,
    Record,
    module_name,
    name_words,
    records,
)
from physrag.registry.loader import parse_registry
from physrag.registry.models import Source
from support.benchmark import registry_document, source_entry

ESCAPE = "\N{ESCAPE}"
REALS = "\N{DOUBLE-STRUCK CAPITAL R}"
FILE = f"""\
namespace Mechanics

/-- The Poisson bracket of two
observables. -/
@[simp]
def poissonBracket (f g : Nat) :
    Nat := f + g

theorem poissonBracket_comm (f g : Nat) : poissonBracket f g = poissonBracket g f := by
  simp [poissonBracket, Nat.add_comm]

def even : Nat → Bool
  | 0 => true
  | _ => false

structure Particle where
  mass : Nat

/-- Uses {ESCAPE}[31m escapes. -/
axiom energy_conserved : True
end Mechanics
"""


def source(subdirectory: str | None = None) -> Source:
    extra = {"subdirectory": subdirectory} if subdirectory else {}
    document = registry_document(
        source_entry("example", "https://github.com/example/Example.git", "Example", **extra)
    )
    return parse_registry(yaml.safe_dump(document)).sources[0]


@pytest.mark.parametrize(
    ("name", "words"),
    [
        ("Mechanics.poissonBracket_comm", "mechanics poisson bracket comm"),
        ("HTTPServer.parseURL2", "http server parse url2"),
        ("LorentzGroup.toSL2C", "lorentz group to sl2 c"),
        (f"{REALS}.sqrt_nonneg", f"{REALS} sqrt nonneg"),
        ("", ""),
    ],
)
def test_names_split_into_words(name: str, words: str) -> None:
    assert name_words(name) == words


def test_module_names_follow_the_path() -> None:
    assert module_name(source(), "Example/Mechanics/Basic.lean") == "Example.Mechanics.Basic"
    assert module_name(source("lib"), "lib/Example/A.lean") == "Example.A"


def test_each_declaration_keeps_its_doc_and_statement() -> None:
    found = {record.name: record for record in records(source(), "Example/A.lean", FILE)}
    assert list(found) == [
        "Mechanics.poissonBracket",
        "Mechanics.poissonBracket_comm",
        "Mechanics.even",
        "Mechanics.Particle",
        "Mechanics.energy_conserved",
    ]
    bracket = found["Mechanics.poissonBracket"]
    assert bracket == Record(
        source="example",
        path="Example/A.lean",
        line=6,
        kind="def",
        name="Mechanics.poissonBracket",
        module="Example.A",
        doc="The Poisson bracket of two observables.",
        statement="def poissonBracket (f g : Nat) : Nat",
    )
    assert bracket.text() == (
        "def Mechanics.poissonBracket\n"
        "mechanics poisson bracket\n"
        "Example.A\n"
        "The Poisson bracket of two observables.\n"
        "def poissonBracket (f g : Nat) : Nat"
    )
    assert bracket.to_json() == ["example", "Example/A.lean", 6, "def", "Mechanics.poissonBracket"]
    assert found["Mechanics.poissonBracket_comm"].statement == (
        "theorem poissonBracket_comm (f g : Nat) : poissonBracket f g = poissonBracket g f"
    )
    assert found["Mechanics.poissonBracket_comm"].doc == ""
    assert found["Mechanics.even"].statement == "def even : Nat → Bool"
    assert found["Mechanics.Particle"].statement == "structure Particle"
    conserved = found["Mechanics.energy_conserved"]
    assert conserved.doc == "Uses [31m escapes."
    assert conserved.statement == "axiom energy_conserved : True end Mechanics"


def test_long_statements_are_cut() -> None:
    text = "theorem long : " + " ∧ ".join(["True"] * 1000) + " := by trivial\n"
    (record,) = records(source(), "Example/Long.lean", text)
    assert len(record.statement) == MAX_STATEMENT_CHARS
    assert record.text().startswith("theorem long\nlong\nExample.Long\ntheorem long : True ∧")
