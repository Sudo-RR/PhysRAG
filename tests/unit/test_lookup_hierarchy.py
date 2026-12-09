"""The hierarchy of an index's declarations: library, role, directories, namespace, API map."""

from __future__ import annotations

from physrag.lookup.hierarchy import (
    API_MAP,
    FRAMEWORK,
    GLOBAL,
    LEVELS,
    LIBRARY,
    MODULE,
    NAMESPACE,
    OTHER_ROLE,
    ROLE,
    SUBJECT,
    api_map_directories,
    api_map_of,
    label_rows,
    module_parts,
    namespace,
    role,
)


def test_each_kind_has_a_role() -> None:
    assert [role(kind) for kind in ("structure", "inductive", "class", "class inductive")] == [
        "structure",
        "structure",
        "interface",
        "interface",
    ]
    assert {role(kind) for kind in ("def", "abbrev", "opaque", "axiom")} == {"definition"}
    assert {role(kind) for kind in ("theorem", "lemma")} == {"property"}
    assert role("instance") == "instance"
    assert role("macro") == OTHER_ROLE


def test_a_module_name_has_the_parts_of_its_path() -> None:
    assert module_parts("Mathlib/Algebra/Group/Basic.lean") == (
        "Mathlib",
        "Algebra",
        "Group",
        "Basic",
    )
    assert module_parts("Mathlib.lean") == ("Mathlib",)


def test_a_namespace_is_the_name_without_its_last_part() -> None:
    assert namespace("Matrix.det_mul") == "Matrix"
    assert namespace("CategoryTheory.Limits.cone") == "CategoryTheory.Limits"
    assert namespace("add_comm") == ""
    assert namespace("") == ""


def test_the_nearest_mapped_directory_holds_a_file() -> None:
    directories = api_map_directories(
        [
            "Physlib/Mechanics/API-map.md",
            "Physlib/Mechanics/Rigid/API-map.md",
            "Physlib/Mechanics/Basic.lean",
            "Physlib/Notes/Not-an-API-map.md",
        ]
    )
    assert directories == {"Physlib/Mechanics", "Physlib/Mechanics/Rigid"}
    assert api_map_of("Physlib/Mechanics/Rigid/Body/Spin.lean", directories) == (
        "Physlib/Mechanics/Rigid"
    )
    assert api_map_of("Physlib/Mechanics/Basic.lean", directories) == "Physlib/Mechanics"
    assert api_map_of("Physlib/Waves.lean", directories) is None
    assert api_map_of("Physlib/Waves.lean", api_map_directories(["API-map.md"])) == "."


def test_every_level_labels_a_served_row() -> None:
    rows = [
        ["physlib", "Physlib/Mechanics/Rigid/Body.lean", 3, "theorem", "Mechanics.spin_comm"],
        ["mathlib", "Mathlib/Order.lean", 9, "class", "Lattice"],
        ["physlib", "Physlib/Hidden.lean", 1, "def", "hidden"],
    ]
    labels = label_rows(rows, ["physlib", "mathlib", ""], {"physlib": {"Physlib/Mechanics"}})
    assert set(labels) == set(LEVELS)
    first, second, unserved = ({level: labels[level][row] for level in LEVELS} for row in range(3))
    assert first == {
        GLOBAL: GLOBAL,
        LIBRARY: "physlib",
        ROLE: "physlib property",
        SUBJECT: "physlib:Physlib/Mechanics",
        FRAMEWORK: "physlib:Physlib/Mechanics/Rigid",
        NAMESPACE: "Mechanics",
        API_MAP: "physlib:Physlib/Mechanics",
        MODULE: "physlib:Physlib/Mechanics/Rigid/Body",
    }
    assert second == {
        GLOBAL: GLOBAL,
        LIBRARY: "mathlib",
        ROLE: "mathlib interface",
        SUBJECT: "mathlib:Mathlib/Order",
        FRAMEWORK: "mathlib:Mathlib/Order",
        NAMESPACE: "",
        API_MAP: None,
        MODULE: "mathlib:Mathlib/Order",
    }
    assert set(unserved.values()) == {None}
