from __future__ import annotations

import copy
from typing import Any

import pytest
import yaml

from physrag.registry.checks import path_glob_problems, ref_problems, url_problems
from physrag.registry.loader import RegistryInvalid, parse_registry

ALLOWED = ("github.com",)


def problems_in(document: dict[str, Any]) -> list[tuple[str, str]]:
    with pytest.raises(RegistryInvalid) as raised:
        parse_registry(yaml.safe_dump(document))
    return [(problem.location, problem.message) for problem in raised.value.problems]


# URLs


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/leanprover-community/physlib.git",
        "https://github.com/TauCetiProject/TauCeti",
        "https://GitHub.com/owner/repo.git",
        "https://github.com/owner/repo/blob/main/SECURITY.md",
    ],
)
def test_safe_urls_pass(url: str) -> None:
    assert url_problems(url, ALLOWED, "url") == []


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("http://github.com/owner/repo.git", "scheme 'http' is not allowed"),
        ("git@github.com:owner/repo.git", "scheme '' is not allowed"),
        ("file:///etc/passwd", "scheme 'file' is not allowed"),
        ("https://token@github.com/owner/repo.git", "embedded credentials"),
        ("https://user:secret@github.com/owner/repo.git", "embedded credentials"),
        ("https://github.com@evil.example/owner/repo.git", "embedded credentials"),
        (
            "https://github.com@evil.example/owner/repo.git",
            "'evil.example' is not in allowed_hosts",
        ),
        ("https://gitlab.com/owner/repo.git", "'gitlab.com' is not in allowed_hosts"),
        ("https:///owner/repo.git", "has no host"),
        ("https://github.com:8443/owner/repo.git", "explicit port"),
        ("https://github.com:not-a-port/owner/repo.git", "is not a valid URL"),
        ("https://github.com/owner/repo.git?ref=main", "query strings and fragments"),
        ("https://github.com/owner/repo.git#main", "query strings and fragments"),
        ("https://github.com/owner/../other/repo.git", "path must be plain segments"),
        ("https://github.com/owner/%2e%2e/repo.git", "path must be plain segments"),
        ("https://github.com", "path must be plain segments"),
        ("https://github.com/", "path must be plain segments"),
        (" https://github.com/owner/repo.git", "whitespace, backslashes or control"),
        ("https://github.com\\@evil.example/repo", "whitespace, backslashes or control"),
        ("https://github.com/owner/repo\x00.git", "whitespace, backslashes or control"),
    ],
)
def test_unsafe_urls_are_rejected(url: str, expected: str) -> None:
    messages = [problem.message for problem in url_problems(url, ALLOWED, "url")]
    assert any(expected in message for message in messages), messages


# Refs and paths


@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/main",
        "refs/heads/feature/x",
        "refs/tags/v4.36.0",
        "fc4f59e577feb1a4956671bc04ac18aaaf8cd842",
    ],
)
def test_well_formed_refs_pass(ref: str) -> None:
    assert ref_problems(ref, "ref") == []


@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/a..b",
        "refs/heads/.hidden",
        "refs/heads/branch.lock",
        "refs/heads//double",
        "refs/heads/trailing/",
        "refs/heads/trailing.",
    ],
)
def test_malformed_refs_are_rejected(ref: str) -> None:
    assert [problem.location for problem in ref_problems(ref, "ref")] == ["ref"]


@pytest.mark.parametrize("pattern", ["**/API-map.md", "docs/**/*.md", "README.md"])
def test_document_globs_inside_the_repository_pass(pattern: str) -> None:
    assert path_glob_problems(pattern, "documents[0]") == []


@pytest.mark.parametrize("pattern", ["../secrets/*.md", "docs/./x.md", "docs/.."])
def test_document_globs_cannot_leave_the_repository(pattern: str) -> None:
    assert len(path_glob_problems(pattern, "documents[0]")) == 1


# Rules across fields, through the full loader


def test_audited_source_is_valid(document: dict[str, Any], audited_source: dict[str, Any]) -> None:
    document["sources"].append(audited_source)
    parse_registry(yaml.safe_dump(document))


def test_ids_must_be_unique(document: dict[str, Any], source: dict[str, Any]) -> None:
    duplicate = copy.deepcopy(source)
    duplicate["url"] = "https://github.com/example/Other.git"
    document["sources"].append(duplicate)
    assert problems_in(document) == [("sources[1].id", "'example' is already used by sources[0]")]


def test_same_repository_cannot_be_registered_twice(
    document: dict[str, Any], source: dict[str, Any]
) -> None:
    duplicate = copy.deepcopy(source)
    duplicate["id"] = "example_again"
    duplicate["url"] = "https://GITHUB.com/Example/example"
    document["sources"].append(duplicate)
    assert problems_in(document) == [("sources[1].url", "same repository as sources[0]")]


def test_invalid_urls_are_not_also_reported_as_duplicates(
    document: dict[str, Any], source: dict[str, Any]
) -> None:
    source["url"] = "http://github.com/example/Example.git"
    duplicate = copy.deepcopy(source)
    duplicate["id"] = "example_again"
    document["sources"].append(duplicate)
    locations = [location for location, _ in problems_in(document)]
    assert locations == ["sources[0].url", "sources[1].url"]


def test_root_modules_must_be_unique(document: dict[str, Any], source: dict[str, Any]) -> None:
    source["roots"].append({"module": "Example", "tier": "alpha"})
    assert problems_in(document) == [("sources[0].roots[1].module", "'Example' is listed twice")]


def test_excluded_modules_must_lie_inside_a_root(
    document: dict[str, Any], source: dict[str, Any]
) -> None:
    source["exclude"] = ["Example.Old", "Example", "Other.Thing", "ExampleMore.Thing"]
    assert problems_in(document) == [
        ("sources[0].exclude[1]", "'Example' is not inside any of the roots"),
        ("sources[0].exclude[2]", "'Other.Thing' is not inside any of the roots"),
        ("sources[0].exclude[3]", "'ExampleMore.Thing' is not inside any of the roots"),
    ]


def test_document_globs_are_checked(document: dict[str, Any], source: dict[str, Any]) -> None:
    source["documents"] = ["../outside/*.md"]
    assert [location for location, _ in problems_in(document)] == ["sources[0].documents[0]"]


def test_fixed_elaboration_ref_is_checked(document: dict[str, Any], source: dict[str, Any]) -> None:
    source["elaboration_ref"] = {"ref": "refs/tags/v1..2"}
    assert [location for location, _ in problems_in(document)] == ["sources[0].elaboration_ref.ref"]


def test_audited_execution_requires_source_only_head_tag_selector_and_policy(
    document: dict[str, Any], audited_source: dict[str, Any]
) -> None:
    del audited_source["elaboration_ref"]
    del audited_source["trust"]["head"]
    del audited_source["trust"]["policy_url"]
    document["sources"] = [audited_source]
    assert [location for location, _ in problems_in(document)] == [
        "sources[0].trust.head",
        "sources[0].elaboration_ref",
        "sources[0].trust.policy_url",
    ]


def test_audited_execution_rejects_a_fixed_elaboration_ref(
    document: dict[str, Any], audited_source: dict[str, Any]
) -> None:
    audited_source["elaboration_ref"] = {"ref": "refs/tags/v1.0.0"}
    document["sources"] = [audited_source]
    assert [location for location, _ in problems_in(document)] == ["sources[0].elaboration_ref"]


def test_policy_url_must_be_on_an_allowed_host(
    document: dict[str, Any], audited_source: dict[str, Any]
) -> None:
    audited_source["trust"]["policy_url"] = "https://example.org/SECURITY.md"
    document["sources"] = [audited_source]
    assert problems_in(document) == [
        ("sources[0].trust.policy_url", "host 'example.org' is not in allowed_hosts")
    ]


def test_policy_must_be_known(document: dict[str, Any], audited_source: dict[str, Any]) -> None:
    audited_source["elaboration_ref"]["policy"] = "made_up"
    document["sources"] = [audited_source]
    assert problems_in(document) == [
        (
            "sources[0].elaboration_ref.policy",
            "unknown policy 'made_up'; known policies: tauceti_security",
        )
    ]


def test_policy_applies_only_to_its_repository(
    document: dict[str, Any], audited_source: dict[str, Any]
) -> None:
    audited_source["url"] = "https://github.com/example/Fork.git"
    document["sources"] = [audited_source]
    assert problems_in(document) == [
        (
            "sources[0].elaboration_ref.policy",
            "'tauceti_security' applies only to github.com/taucetiproject/tauceti",
        )
    ]


def test_subdirectory_stays_inside_the_repository(
    document: dict[str, Any], source: dict[str, Any]
) -> None:
    source["subdirectory"] = "lean/../.."
    assert [location for location, _ in problems_in(document)] == ["sources[0].subdirectory"]
