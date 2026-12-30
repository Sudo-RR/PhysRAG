from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from physrag.lookup.order import (
    MAX_ORDER_BYTES,
    Library,
    LibraryRoot,
    OrderInvalid,
    load_order,
    load_schema,
    parse_order,
)
from physrag.registry.loader import load_registry, parse_registry
from physrag.registry.models import Registry
from support.benchmark import registry_document, source_entry

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMITTED = REPO_ROOT / "config" / "lookup.yaml"
REGISTRY = REPO_ROOT / "config" / "sources.yaml"


def registry(*, far_enabled: bool = True) -> Registry:
    roots = [{"module": "Core", "tier": "reviewed"}, {"module": "Extra", "tier": "alpha"}]
    return parse_registry(
        yaml.safe_dump(
            registry_document(
                source_entry("lib", "https://github.com/example/Lib.git", "Core", roots=roots),
                source_entry("maths", "https://github.com/example/Maths.git", "Maths"),
                source_entry(
                    "far", "https://github.com/example/Far.git", "Far", enabled=far_enabled
                ),
            )
        )
    )


def document(**changes: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "schema_version": 1,
        "libraries": [
            {"id": "core", "name": "Core", "roots": [{"source": "lib", "module": "Core"}]},
            {"id": "extra", "name": "Extra", "roots": [{"source": "lib", "module": "Extra"}]},
            {"id": "maths", "name": "Maths", "roots": [{"source": "maths", "module": "Maths"}]},
            {"id": "far", "name": "Far Away", "roots": [{"source": "far", "module": "Far"}]},
        ],
        "mathematics_first": "maths",
        "per_library": 5,
    }
    raw.update(changes)
    return raw


def problems_in(raw: dict[str, Any], against: Registry | None = None) -> list[tuple[str, str]]:
    with pytest.raises(OrderInvalid) as raised:
        parse_order(yaml.safe_dump(raw), against or registry())
    return [(problem.location, problem.message) for problem in raised.value.problems]


def test_schema_is_valid_draft_2020_12() -> None:
    Draft202012Validator.check_schema(load_schema())


def test_committed_order_is_adr_0005s_and_matches_the_registry() -> None:
    order = load_order(COMMITTED, load_registry(REGISTRY))
    assert [(library.id, library.name) for library in order.libraries] == [
        ("frontier", "PhyslibFrontier"),
        ("physlib", "Physlib"),
        ("mathlib", "Mathlib"),
    ]
    assert [library.id for library in order.off] == ["physlib-alpha"]
    assert order.off[0].roots == (
        LibraryRoot("physlib", "PhyslibAlpha"),
        LibraryRoot("physlib", "QuantumInfo"),
    )
    assert [library.id for library in order.ordered(mathematics=True)] == [
        "mathlib",
        "frontier",
        "physlib",
    ]
    assert order.per_library == 5


def test_order_is_parsed() -> None:
    order = parse_order(yaml.safe_dump(document()), registry())
    assert order.libraries[0] == Library("core", "Core", (LibraryRoot("lib", "Core"),))
    assert order.mathematics_first == "maths"
    assert order.per_library == 5
    assert [library.id for library in order.ordered(mathematics=False)] == [
        "core",
        "extra",
        "maths",
        "far",
    ]
    assert [library.id for library in order.ordered(mathematics=True)] == [
        "maths",
        "core",
        "extra",
        "far",
    ]
    assert {root: library.id for root, library in order.library_of().items()} == {
        LibraryRoot("lib", "Core"): "core",
        LibraryRoot("lib", "Extra"): "extra",
        LibraryRoot("maths", "Maths"): "maths",
        LibraryRoot("far", "Far"): "far",
    }


def test_one_library_may_hold_roots_of_several_sources() -> None:
    raw = document()
    raw["libraries"][0]["roots"].append({"source": "maths", "module": "Maths"})
    del raw["libraries"][2]
    raw["mathematics_first"] = "core"
    order = parse_order(yaml.safe_dump(raw), registry())
    assert order.ordered(mathematics=True) == order.libraries


def test_a_library_switched_off_is_left_out_but_still_places_its_roots() -> None:
    raw = document()
    raw["libraries"][1]["enabled"] = False
    order = parse_order(yaml.safe_dump(raw), registry())
    assert [library.id for library in order.libraries] == ["core", "maths", "far"]
    assert [library.id for library in order.off] == ["extra"]
    assert order.switched_off() == frozenset({LibraryRoot("lib", "Extra")})
    assert LibraryRoot("lib", "Extra") not in order.library_of()


def test_the_mathematics_library_and_at_least_one_library_must_be_on() -> None:
    raw = document()
    for library in raw["libraries"]:
        library["enabled"] = False
    assert problems_in(raw) == [
        ("mathematics_first", "no library has the ID maths"),
        ("libraries", "every library is switched off"),
    ]


def test_every_problem_is_reported() -> None:
    raw = document(mathematics_first="algebra")
    raw["libraries"][1]["id"] = "core"
    raw["libraries"][1]["roots"].append({"source": "lib", "module": "Core"})
    raw["libraries"][2]["roots"] = [
        {"source": "maths", "module": "Mathematics"},
        {"source": "nowhere", "module": "Maths"},
    ]
    assert problems_in(raw) == [
        ("libraries[1].id", "library core again"),
        ("libraries[1].roots[1]", "lib Core is already in core"),
        ("libraries[2].roots[0]", "the registry has no root Mathematics in source maths"),
        ("libraries[2].roots[1]", "the registry has no root Maths in source nowhere"),
        ("mathematics_first", "no library has the ID algebra"),
        ("libraries", "root Maths of source maths is in no library"),
    ]


def test_a_disabled_source_may_be_left_out() -> None:
    raw = document()
    del raw["libraries"][3]
    assert problems_in(raw) == [("libraries", "root Far of source far is in no library")]
    order = parse_order(yaml.safe_dump(raw), registry(far_enabled=False))
    assert [library.id for library in order.libraries] == ["core", "extra", "maths"]


@pytest.mark.parametrize(
    ("changes", "location"),
    [
        ({"per_library": 51}, "per_library"),
        ({"per_library": 0}, "per_library"),
        ({"libraries": []}, "libraries"),
        ({"mathematics_first": "Maths"}, "mathematics_first"),
        ({"surprise": True}, "(document)"),
    ],
)
def test_the_schema_is_enforced(changes: dict[str, Any], location: str) -> None:
    assert [found for found, _ in problems_in(document(**changes))] == [location]


def test_a_library_needs_a_root_and_a_plain_name() -> None:
    raw = document()
    raw["libraries"][0]["roots"] = []
    raw["libraries"][1]["name"] = "Extra‮"
    locations = [location for location, _ in problems_in(raw)]
    assert "libraries[0].roots" in locations
    assert any(location.startswith("libraries[1].name") for location in locations)


def test_files_are_read_strictly(tmp_path: Path) -> None:
    path = tmp_path / "lookup.yaml"
    with pytest.raises(OrderInvalid, match="1 problem"):
        load_order(path, registry())
    path.write_bytes(b"x" * (MAX_ORDER_BYTES + 1))
    with pytest.raises(OrderInvalid) as raised:
        load_order(path, registry())
    assert raised.value.problems[0].message.startswith("is larger than")
    path.write_text("libraries: [\n", encoding="utf-8")
    with pytest.raises(OrderInvalid) as raised:
        load_order(path, registry())
    assert "invalid YAML" in raised.value.problems[0].message
    path.write_text(yaml.safe_dump(document()), encoding="utf-8")
    assert load_order(path, registry()).per_library == 5
