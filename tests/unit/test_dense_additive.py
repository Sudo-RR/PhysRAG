from __future__ import annotations

import time

import pytest

from physrag.benchmark.baseline_a import declarations
from physrag.dense.additive import (
    MAX_RUN_PARTS,
    Attribute,
    Namer,
    Translation,
    UsedNames,
    file_attributes,
    guess_name,
    mask,
    split_case,
    translate_doc,
    translate_statement,
    used_elsewhere,
)


@pytest.mark.parametrize(
    ("name", "guess"),
    [
        ("mul_comm", "add_comm"),
        ("one_mul", "zero_add"),
        ("mul_one", "add_zero"),
        ("inv_inv", "neg_neg"),
        ("mul_inv_cancel", "add_neg_cancel"),
        ("prod_le_prod", "sum_le_sum"),
        ("norm_div_le", "norm_sub_le"),
        ("mul_comm'", "add_comm'"),
        ("MonoidHom", "AddMonoidHom"),
        ("CommMonoid", "AddCommMonoid"),
        ("mulSupport", "support"),
        ("mulIndicator", "indicator"),
        ("orderOf_pos", "addOrderOf_pos"),
        ("IsScalarTower", "VAddAssocClass"),
        ("isRegular_iff", "isAddRegular_iff"),
        ("one_le", "nonneg"),
        ("smul_comm", "vadd_comm"),
        ("prod_pow", "sum_nsmul"),
        # Mathlib's own example: a name part in capitals keeps `LE_zero` from `Nonpos`.
        ("eventuallyLE_one", "eventuallyLE_zero"),
        ("Finset", "Finset"),
    ],
)
def test_names_are_guessed_as_mathlib_guesses_them(name: str, guess: str) -> None:
    assert guess_name(name) == guess


def test_names_split_at_case_changes_and_underscores() -> None:
    # Mathlib's example for String.splitCase.
    assert split_case("InvHMulLEConjugate₂SMul_ne_top") == [
        *("Inv", "HMul", "LE", "Conjugate₂", "SMul", "_", "ne", "_", "top")
    ]
    assert guess_name("InvHMulLEConjugate₂SMul_ne_top") == "NegHAddLEConjugate₂VAdd_ne_top"
    # As in Lean, a name that ends in one of the capital endings leaves an empty part.
    assert split_case("CoeTC") == ["CoeTC", ""]
    assert split_case("") == [""]


def test_comments_strings_and_characters_are_blanked_in_place() -> None:
    segments = [
        ("a ", True),
        ("-- c", False),
        ("\n", True),
        ("/- b /- n -/ c -/", False),
        (" d ", True),
        ('"s \\" t"', False),
        (" ", True),
        ("'\"'", False),
        (" f' g", True),
    ]
    text = "".join(segment for segment, _ in segments)
    assert mask(text) == "".join(
        segment if kept else " " * len(segment) for segment, kept in segments
    )
    assert mask('x "open') == "x      "
    assert mask("x /- open\nmore") == "x        \n    "


LEAN = """\
namespace Algebra

/-- The product commutes. -/
@[to_additive]
theorem mul_comm' (a b : G) : a * b = b * a := sorry

@[simp, to_additive (attr := simp) /-- The sum, [with brackets], commutes. -/]
theorem prod_comm : True := trivial

@[to_additive existing add_one] -- a comment
@[simp]
theorem mul_one' : True := trivial

@[to_additive self] theorem selfish : True := trivial

@[to_additive? none]
theorem hidden : True := trivial

@[to_additive
  sum_nonneg]
theorem one_le_prod : True := trivial

@[to_additive_ignore_args 1]
theorem ignored : True := trivial

-- @[to_additive] theorem commented : True := trivial
def text : String := "@[to_additive] theorem quoted"

@[to_additive]
instance : Inhabited G := sorry

@[to_additive] alias mul_comm'' := mul_comm'

@[to_additive (reorder := 1 2) _root_.Top.top_add]
lemma Top.top_mul : True := trivial

attribute [to_additive] mul_comm'

end Algebra

attribute [to_additive] One Mul
  MulOne
attribute [simp, to_additive existing (attr := simp) add_def] Algebra.mul_def
insert_to_additive_translation QuotientGroup QuotientAddGroup
@[to_additive
"""


def fields(attribute: Attribute) -> tuple[str, str, str]:
    return attribute.hint, attribute.target, attribute.doc


def test_attributes_are_read_with_their_declarations() -> None:
    found = file_attributes(LEAN, declarations(LEAN))
    assert [(each.declaration.name, *fields(each.attribute)) for each in found.tagged] == [
        ("Algebra.mul_comm'", "", "", ""),
        ("Algebra.prod_comm", "", "", " The sum, [with brackets], commutes. "),
        ("Algebra.mul_one'", "existing", "add_one", ""),
        ("Algebra.selfish", "self", "", ""),
        ("Algebra.hidden", "none", "", ""),
        ("Algebra.one_le_prod", "", "sum_nonneg", ""),
        ("Algebra.Top.top_mul", "", "_root_.Top.top_add", ""),
    ]
    assert [(each.names, each.scope, *fields(each.attribute)) for each in found.commands] == [
        (("mul_comm'",), ("Algebra",), "", "", ""),
        (("One", "Mul", "MulOne"), (), "", "", ""),
        (("Algebra.mul_def",), (), "existing", "add_def", ""),
        (("QuotientGroup",), (), "existing", "_root_.QuotientAddGroup", ""),
    ]


def test_text_without_the_attribute_is_not_read() -> None:
    found = file_attributes("theorem mul_comm : True := trivial\n", [])
    assert (found.tagged, found.commands) == ((), ())


def attribute(hint: str = "", target: str = "") -> Attribute:
    return Attribute(0, hint, target, "")  # type: ignore[arg-type]


def test_additive_names_follow_mathlibs_target_names() -> None:
    namer = Namer(
        [
            Translation("MonoidHom.map_mul", attribute()),
            Translation("MonoidHom", attribute()),
            Translation("Finset.one_le_prod", attribute(target="sum_nonneg")),
            Translation("A.B.c_mul", attribute(target="X.d_add")),
            Translation("Top.top_mul", attribute(target="_root_.Other.top_add")),
            Translation("Prod.fst_mul", attribute()),
            Translation("selfish", attribute("self")),
            Translation("hidden", attribute("none")),
            Translation("mul_one'", attribute("existing", "add_one")),
            # Only the first translation of a declaration counts.
            Translation("mul_one'", attribute()),
        ]
    )
    assert namer.name("MonoidHom") == "AddMonoidHom"
    # The namespace is translated through the source's own translations.
    assert namer.name("MonoidHom.map_mul") == "AddMonoidHom.map_add"
    assert namer.namespace("MonoidHom.Ext.foo") == "AddMonoidHom.Ext.foo"
    assert namer.name("Prod.fst_mul") == "Prod.fst_add"
    # An explicit name keeps the original's depth, unless it starts at the root.
    assert namer.name("Finset.one_le_prod") == "Finset.sum_nonneg"
    assert namer.name("A.B.c_mul") == "A.X.d_add"
    assert namer.name("Top.top_mul") == "Other.top_add"
    assert namer.name("selfish") == "selfish"
    assert namer.name("hidden") is None
    assert namer.name("mul_one'") == "add_one"
    assert namer.name("unknown") is None
    assert namer.namespace("") == ""


def test_a_name_counts_as_used_in_other_files_only() -> None:
    used = UsedNames()
    used.add(0, "theorem t : add_comm = Finset.sum_le_sum.trans := AddMonoidHom.map_add")
    used.add(1, "example := add_comm ▸ (f.map_add x).symm\nopen Finset in sum_nonneg ext")
    used.add(1, "add_comm a.b.c.d.e.f.g.h")
    assert used.elsewhere("add_comm", 0)
    assert used.elsewhere("add_comm", 1)
    assert used.elsewhere("Finset.sum_le_sum", 1)
    assert not used.elsewhere("Finset.sum_le_sum", 0)
    assert used.elsewhere("map_add", 0)
    assert not used.elsewhere("missing", 0)
    # Runs of up to MAX_RUN_PARTS parts count.
    assert used.elsewhere(".".join("abcdefgh"[:MAX_RUN_PARTS]), 0)
    assert not used.elsewhere(".".join("abcdefgh"[: MAX_RUN_PARTS + 1]), 0)

    assert used_elsewhere(used, "Finset.prod_le_prod", "Finset.sum_le_sum", 1)
    assert not used_elsewhere(used, "Finset.prod_le_prod", "Finset.sum_le_sum", 0)
    # The last part alone counts only when the namespace is unchanged.
    assert used_elsewhere(used, "Finset.one_le_prod", "Finset.sum_nonneg", 0)
    assert not used_elsewhere(used, "Units.ext", "AddUnits.ext", 0)
    assert used_elsewhere(used, "MonoidHom.map_mul", "AddMonoidHom.map_add", 1)
    assert not used_elsewhere(used, "MonoidHom.map_one", "AddMonoidHom.map_zero", 0)


def test_the_table_of_used_names_is_capped() -> None:
    used = UsedNames(limit=2)
    used.add(0, "a b c")
    assert sum(used.elsewhere(name, 1) for name in "abc") == 2


def test_docs_and_statements_are_put_in_additive_words() -> None:
    assert translate_doc(
        "The product of Products is multiplicative; productive. ∏ x, a * b / c"
    ) == ("The sum of Sums is additive; productive. ∑ x, a + b - c")
    namer = Namer([Translation("MonoidHom", attribute())])
    statement = "theorem map_mul (f : MonoidHom M N) : f (a * b) = f a * f b ∧ ∏ i, g i = mul_comm"
    assert translate_statement(statement, "MonoidHom.map_mul", "AddMonoidHom.map_add", namer) == (
        "theorem map_add (f : AddMonoidHom M N) : f (a + b) = f a + f b ∧ ∑ i, g i = mul_comm"
    )


@pytest.mark.parametrize(
    ("statement", "additive"),
    [
        ("theorem t : ∀ a : M, 1 * a = a", "theorem t : ∀ a : M, 0 + a = a"),
        ("theorem t (a : G) : a / a = 1", "theorem t (a : G) : a - a = 0"),
        ("theorem t (a : G) : a⁻¹⁻¹ = a", "theorem t (a : G) : (-(-a)) = a"),
        ("theorem t : (a * b)⁻¹ = b⁻¹ * f.x⁻¹", "theorem t : (-(a + b)) = (-b) + (-f.x)"),
        ("theorem t : (1 : M)⁻¹ = 1", "theorem t : (-(0 : M)) = 0"),
        # A 1 beside + or -, or an exponent 1, is a number whose type stays: it stays.
        ("theorem t : a ^ (n + 1) = a ^ n * a ^ 1", "theorem t : a ^ (n + 1) = a ^ n + a ^ 1"),
        ("theorem t : 1 - x ≤ y ∧ x-1 = h.1 + 10", "theorem t : 1 - x ≤ y ∧ x-1 = h.1 + 10"),
        ("theorem t : 1 • b = b ∧ 1 ^ n = 1", "theorem t : 0 • b = b ∧ 0 ^ n = 0"),
    ],
)
def test_statements_put_inverses_and_the_identity_in_additive_form(
    statement: str, additive: str
) -> None:
    assert translate_statement(statement, "t", "t", Namer([])) == additive


ODD = """\
)] ] stray closers
section
@[aesop safe (rule_sets := [Algebra]), to_additive add_a]
theorem mul_a : True := trivial
@[to_additive]
@[to_additive add_b]
@[simp]
theorem mul_b : True := trivial
end
"""


def test_odd_lists_are_read() -> None:
    found = file_attributes(ODD, declarations(ODD))
    assert [(tagged.declaration.name, tagged.attribute.target) for tagged in found.tagged] == [
        ("mul_a", "add_a"),
        ("mul_b", ""),
        ("mul_b", "add_b"),
    ]


def test_hostile_text_is_read_in_linear_time() -> None:
    hostile = (
        "@[to_additive]\n" * 50_000
        + "@[" * 50_000
        + "(" * 50_000
        + '"' * 3
        + "/-" * 50_000
        + "\ntheorem t : True := trivial\n"
        + "x." * 100_000
        + "x\n"
    )
    started = time.perf_counter()
    found = file_attributes(hostile, declarations(hostile))
    UsedNames().add(0, hostile)
    assert time.perf_counter() - started < 30
    assert found.tagged == ()
