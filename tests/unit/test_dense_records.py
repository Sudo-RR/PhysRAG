from __future__ import annotations

import pytest
import yaml

from physrag.dense.records import (
    MAX_STATEMENT_CHARS,
    Record,
    SourceRecords,
    module_name,
    name_words,
    records,
    statement_of,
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


@pytest.mark.parametrize(
    ("header", "statement"),
    [
        ("theorem t : f (n := 1) = 0 := rfl", "theorem t : f (n := 1) = 0"),
        ("def d (n : Nat := 3) : Nat := n", "def d (n : Nat := 3) : Nat"),
        ("theorem t : let x := 1; x = 1 := rfl", "theorem t : let x := 1; x = 1"),
        ("theorem t : (match n with\n  | 0 => 1\n  | _ => 2) = 1 := rfl",
         "theorem t : (match n with | 0 => 1 | _ => 2) = 1"),
        ("structure S (n : Nat := by exact 1) : Prop\n    extends T n",
         "structure S (n : Nat := by exact 1) : Prop extends T n"),
        ("def d : Nat → Nat\n  | 0 => 1\n  | n => n", "def d : Nat → Nat"),
        ("theorem t : a ∈ Ico [0, 1) := by\n  exact h", "theorem t : a ∈ Ico [0, 1)"),
        ("theorem t : a ∈ (0, 1] := foo (n := 1)", "theorem t : a ∈ (0, 1]"),
        ("theorem t : [0, 1) = s := by\n  simp [a]\n\nopen X", "theorem t : [0, 1) = s"),
    ],
)  # fmt: skip
def test_a_statement_ends_where_the_header_does(header: str, statement: str) -> None:
    (record,) = records(source(), "Example/A.lean", header + "\n")
    assert record.statement == statement
    assert statement_of(record.text()) == statement


def test_a_statement_holds_no_comments() -> None:
    text = """\
/-- The doc. -/
theorem t /- one /- nested -/ := -/ (a : Nat) -- two :=
    -- a whole line
    (b : Nat) :
    /- several
       lines -/
    a = b := by
  sorry
"""
    (record,) = records(source(), "Example/A.lean", text)
    assert record.statement == "theorem t (a : Nat) (b : Nat) : a = b"


def test_long_statements_are_cut() -> None:
    text = "theorem long : " + " ∧ ".join(["True"] * 1000) + " := by trivial\n"
    (record,) = records(source(), "Example/Long.lean", text)
    assert len(record.statement) == MAX_STATEMENT_CHARS
    assert statement_of(record.text()) == f"{record.statement} …"
    assert record.text().startswith("theorem long\nlong\nExample.Long\ntheorem long : True ∧")


ALGEBRA = """\
namespace Algebra

/-- Multiplication commutes. -/
@[to_additive /-- Addition commutes. -/]
theorem mul_comm (a b : G) : a * b = b * a := sorry

/-- The product is monotone. -/
@[to_additive]
theorem prod_le_prod : ∏ i, f i ≤ ∏ i, g i := sorry

@[to_additive]
theorem mul_unused : True := trivial

@[to_additive existing]
theorem mul_zero' : True := trivial

@[to_additive]
theorem one_mul : True := trivial

theorem zero_add : True := trivial

@[to_additive]
theorem plain : True := trivial

@[to_additive add_twice]
theorem mul_twice : True := trivial

@[to_additive add_twice]
theorem mul_twice' : True := trivial

@[to_additive none]
theorem mul_hidden : True := trivial

instance : Inhabited Nat := ⟨0⟩

theorem
    long_name_on_its_own_line : True := trivial

theorem mul_left : True := trivial

end Algebra

attribute [to_additive] Algebra.mul_left Algebra.mul_hidden
"""
USES = """\
example := Algebra.add_comm
example := Algebra.sum_le_sum
example := Algebra.add_twice
open Algebra in example := add_left
example := add_hidden
"""


def test_nameless_declarations_are_left_out_and_long_names_are_found() -> None:
    names = [record.name for record in records(source(), "Example/Algebra.lean", ALGEBRA)]
    assert "" not in names
    assert names[-2:] == ["Algebra.long_name_on_its_own_line", "Algebra.mul_left"]
    # A header with neither a name nor a line after it that starts with one is left out.
    assert records(source(), "Example/Odd.lean", "theorem\n  (x : Nat) : True\ndef") == []


def test_a_source_gains_the_additive_declarations_its_files_use() -> None:
    corpus = SourceRecords(source())
    corpus.add("Example/Algebra.lean", ALGEBRA)
    corpus.add("Example/Uses.lean", USES)
    found = corpus.all()
    declared = records(source(), "Example/Algebra.lean", ALGEBRA)
    assert found[: len(declared)] == declared
    made = found[len(declared) :]
    assert [(record.name, record.line) for record in made] == [
        ("Algebra.add_comm", 5),
        ("Algebra.sum_le_sum", 9),
        ("Algebra.add_twice", 26),
        ("Algebra.add_left", 39),
    ]
    assert corpus.added == 4
    comm, monotone, *_, left = made
    assert comm == Record(
        source="example",
        path="Example/Algebra.lean",
        line=5,
        kind="theorem",
        name="Algebra.add_comm",
        module="Example.Algebra",
        doc="Addition commutes.",
        statement="theorem add_comm (a b : G) : a + b = b + a",
    )
    assert monotone.doc == "The sum is monotone."
    assert monotone.statement == "theorem sum_le_sum : ∑ i, f i ≤ ∑ i, g i"
    assert left.statement == "theorem add_left : True"


def test_commands_find_names_in_the_namespaces_open_where_they_stand() -> None:
    corpus = SourceRecords(source())
    corpus.add(
        "Example/Right.lean",
        "namespace Algebra\n\ntheorem mul_right : True := trivial\n\n"
        "namespace Inner\nattribute [to_additive] mul_right\nend Inner\n\nend Algebra\n\n"
        "attribute [to_additive] Elsewhere.mul_far\n",
    )
    corpus.add("Example/Uses.lean", "example := Algebra.add_right\nexample := Elsewhere.add_far\n")
    assert [record.name for record in corpus.all()] == ["Algebra.mul_right", "Algebra.add_right"]
