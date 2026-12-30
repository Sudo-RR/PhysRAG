from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator

from physrag.registry.loader import (
    MAX_REGISTRY_BYTES,
    RegistryInvalid,
    load_registry,
    load_schema,
    parse_registry,
)
from physrag.registry.models import (
    Execution,
    FixedRef,
    HeadHandling,
    Registry,
    Tier,
    UpdatePolicy,
)


def parse(document: dict[str, Any]) -> Registry:
    return parse_registry(yaml.safe_dump(document))


def problems_in_text(text: str) -> list[tuple[str, str]]:
    with pytest.raises(RegistryInvalid) as raised:
        parse_registry(text)
    return [(problem.location, problem.message) for problem in raised.value.problems]


def problems_in(document: dict[str, Any]) -> list[tuple[str, str]]:
    return problems_in_text(yaml.safe_dump(document))


# The committed registry and schema


def test_schema_is_valid_draft_2020_12() -> None:
    Draft202012Validator.check_schema(load_schema())


def test_committed_registry_matches_the_specification(committed_registry: Path) -> None:
    registry = load_registry(committed_registry)
    by_id = {source.id: source for source in registry.sources}
    assert list(by_id) == ["physlib", "mathlib", "frontier"]
    assert registry.allowed_hosts == ("github.com",)

    physlib = by_id["physlib"]
    assert [(root.module, root.tier) for root in physlib.roots] == [
        ("Physlib", Tier.REVIEWED),
        ("PhyslibAlpha", Tier.ALPHA),
        ("QuantumInfo", Tier.ALPHA),
    ]
    # The maintainer's decision of 8 December 2026: Tau Ceti's folder in Physlib Alpha is out.
    assert physlib.exclude == ("PhyslibAlpha.Mathematics.TauCeti",)
    assert by_id["mathlib"].exclude == ()
    assert by_id["mathlib"].update == UpdatePolicy(poll_seconds=300, track_dependency_pins=True)
    # The maintainer's request of 30 December 2026: PhyslibFrontier, from its GitHub mirror.
    frontier = by_id["frontier"]
    assert frontier.url == "https://github.com/physlib-community/PhyslibFrontier_mirror.git"
    assert [(root.module, root.tier) for root in frontier.roots] == [
        ("PhyslibFrontier", Tier.REVIEWED)
    ]
    assert all(source.trust.execution is Execution.ISOLATED for source in registry.sources)
    assert all(source.enabled for source in registry.sources)


def test_another_source_needs_only_configuration(
    committed_registry: Path, source: dict[str, Any]
) -> None:
    document = yaml.safe_load(committed_registry.read_text(encoding="utf-8"))
    document["sources"].append(source)
    registry = parse(document)
    assert [s.id for s in registry.sources] == ["physlib", "mathlib", "frontier", "example"]


# Parsing and defaults


def test_minimal_source_gets_documented_defaults(document: dict[str, Any]) -> None:
    (parsed,) = parse(document).sources
    assert parsed.enabled is True
    assert parsed.documents == ()
    assert parsed.exclude == ()
    assert parsed.elaboration_ref is None
    assert parsed.trust.head is HeadHandling.ELABORATE
    assert parsed.trust.policy_url is None


def test_loader_defaults_match_schema_defaults(document: dict[str, Any]) -> None:
    properties = load_schema()["$defs"]
    (parsed,) = parse(document).sources
    assert properties["source"]["properties"]["enabled"]["default"] == parsed.enabled
    assert properties["trust"]["properties"]["head"]["default"] == parsed.trust.head


def test_fixed_elaboration_ref_and_disabled_source(
    document: dict[str, Any], source: dict[str, Any]
) -> None:
    source["elaboration_ref"] = {"ref": "refs/tags/v1.0.0"}
    source["enabled"] = False
    (parsed,) = parse(document).sources
    assert parsed.elaboration_ref == FixedRef(ref="refs/tags/v1.0.0")
    assert parsed.enabled is False


# Hostile and malformed YAML


VALID_PREFIX = "schema_version: 1\nallowed_hosts: [github.com]\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (VALID_PREFIX + "sources: &s [1]\nother: *s\n", "aliases are not allowed"),
        (VALID_PREFIX + "schema_version: 1\nsources: []\n", "duplicate key 'schema_version'"),
        ("1: one\n", "keys must be strings"),
        ("sources: [\n", "invalid YAML"),
        ("a: 1\n---\nb: 2\n", "invalid YAML"),
        ("!!python/object/apply:os.system ['echo hi']\n", "invalid YAML"),
    ],
)
def test_unsafe_or_malformed_yaml_is_rejected(text: str, expected: str) -> None:
    ((location, message),) = problems_in_text(text)
    assert expected in message
    assert location.startswith("line ") or location == "(document)"


def test_alias_problem_points_at_its_line() -> None:
    ((location, _),) = problems_in_text(VALID_PREFIX + "sources: &s [1]\nother: *s\n")
    assert location.startswith("line 4,")


def test_empty_document_is_not_a_registry() -> None:
    assert problems_in_text("") == [("(document)", "None is not of type 'object'")]


# Schema problems


def test_control_characters_are_rejected_in_every_field(
    document: dict[str, Any], source: dict[str, Any]
) -> None:
    # Each of these passes its schema pattern, because Python's $ matches before a final "\n".
    source.update(id=source["id"] + "\n", ref=source["ref"] + "\n", subdirectory="Lib\n")
    source["roots"][0]["module"] += "\n"
    source["documents"] = ["docs/*.md\n"]
    assert sorted(problems_in(document)) == [
        (location, "contains a control character, such as a newline")
        for location in (
            "sources[0].documents[0]",
            "sources[0].id",
            "sources[0].ref",
            "sources[0].roots[0].module",
            "sources[0].subdirectory",
        )
    ]


def test_a_control_character_that_breaks_the_schema_is_reported_twice(
    document: dict[str, Any], source: dict[str, Any]
) -> None:
    source["id"] += "\x1b[2J"
    assert [location for location, _ in problems_in(document)] == ["sources[0].id"] * 2


def test_unknown_fields_are_rejected(document: dict[str, Any], source: dict[str, Any]) -> None:
    source["trusted"] = True
    ((location, message),) = problems_in(document)
    assert location == "sources[0]"
    assert "'trusted' was unexpected" in message


@pytest.mark.parametrize(
    ("change", "location"),
    [
        (lambda d: d.update(schema_version=2), "schema_version"),
        (lambda d: d.update(allowed_hosts=["GitHub.com"]), "allowed_hosts[0]"),
        (lambda d: d["sources"][0].update(id="Physlib"), "sources[0].id"),
        (lambda d: d["sources"][0].update(ref="main"), "sources[0].ref"),
        (lambda d: d["sources"][0]["roots"][0].update(tier="trusted"), "sources[0].roots[0].tier"),
        (
            lambda d: d["sources"][0]["update"].update(poll_seconds=30),
            "sources[0].update.poll_seconds",
        ),
        (
            lambda d: d["sources"][0]["update"].update(poll_seconds=True),
            "sources[0].update.poll_seconds",
        ),
        (
            lambda d: d["sources"][0]["licence"].update(spdx="MIT; rm -rf"),
            "sources[0].licence.spdx",
        ),
        (lambda d: d["sources"][0].pop("trust"), "sources[0]"),
        (
            lambda d: d["sources"][0].update(
                elaboration_ref={"ref": "refs/tags/v1", "select": "policy_eligible_tags"}
            ),
            "sources[0].elaboration_ref",
        ),
    ],
)
def test_schema_violations_name_the_field(
    document: dict[str, Any], change: Any, location: str
) -> None:
    change(document)
    assert [found for found, _ in problems_in(document)] == [location]


def test_every_schema_problem_is_reported_in_document_order(
    document: dict[str, Any], source: dict[str, Any]
) -> None:
    document["sources"] = []
    for index in range(11):
        entry = copy.deepcopy(source)
        entry["id"] = f"source{index}"
        entry["url"] = f"https://github.com/example/Source{index}.git"
        if index in {2, 10}:
            entry["adapter"] = "make"
        document["sources"].append(entry)
    assert [location for location, _ in problems_in(document)] == [
        "sources[2].adapter",
        "sources[10].adapter",
    ]


# Reading files


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(RegistryInvalid) as raised:
        load_registry(tmp_path / "absent.yaml")
    (problem,) = raised.value.problems
    assert problem.location == "(file)"
    assert problem.message.startswith("cannot be read")


def test_oversized_file_is_not_parsed(tmp_path: Path) -> None:
    path = tmp_path / "big.yaml"
    path.write_bytes(b"#" * (MAX_REGISTRY_BYTES + 1))
    with pytest.raises(RegistryInvalid) as raised:
        load_registry(path)
    assert "byte limit" in raised.value.problems[0].message


def test_invalid_utf8_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "latin1.yaml"
    path.write_bytes("schema_version: 1 # caf\xe9\n".encode("latin-1"))
    with pytest.raises(RegistryInvalid) as raised:
        load_registry(path)
    assert raised.value.problems[0].message == "is not valid UTF-8"


def test_utf8_bom_is_accepted(tmp_path: Path, document: dict[str, Any]) -> None:
    path = tmp_path / "bom.yaml"
    path.write_bytes(b"\xef\xbb\xbf" + yaml.safe_dump(document).encode("utf-8"))
    assert load_registry(path).sources[0].id == "example"


def test_exception_summarises_problem_count(document: dict[str, Any]) -> None:
    document["schema_version"] = 2
    with pytest.raises(RegistryInvalid, match=r"^1 problem\(s\) in the source registry$"):
        parse(document)


def test_subdirectory_is_loaded(document: dict[str, Any], source: dict[str, Any]) -> None:
    assert parse(document).sources[0].subdirectory is None
    source["subdirectory"] = "projects/lean"
    assert parse(document).sources[0].subdirectory == "projects/lean"
    source["subdirectory"] = "/absolute"
    assert [location for location, _ in problems_in(document)] == ["sources[0].subdirectory"]
