"""Registry rules the JSON Schema cannot express: URL safety, uniqueness and trust consistency."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass
from urllib.parse import urlsplit

from physrag.policy import POLICIES
from physrag.registry.models import (
    Execution,
    FixedRef,
    HeadHandling,
    PolicyTagSelector,
    Registry,
    Source,
)
from physrag.registry.urls import comparable_url

_URL_PATH_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")


@dataclass(frozen=True, slots=True)
class Problem:
    """One reason a registry is invalid. ``location`` names the field, e.g. ``sources[2].url``."""

    location: str
    message: str


def url_problems(url: str, allowed_hosts: Collection[str], location: str) -> list[Problem]:
    """https on an allowed host; no credentials, port, query, fragment or dot segments."""
    if any(char.isspace() or char == "\\" or not char.isprintable() for char in url):
        return [Problem(location, "contains whitespace, backslashes or control characters")]
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as error:
        return [Problem(location, f"is not a valid URL: {error}")]

    problems: list[Problem] = []
    if parts.scheme != "https":
        problems.append(Problem(location, f"scheme {parts.scheme!r} is not allowed; use https"))
    if parts.username is not None or parts.password is not None:
        problems.append(Problem(location, "embedded credentials are not allowed"))
    if not parts.hostname:
        problems.append(Problem(location, "has no host"))
    elif parts.hostname not in allowed_hosts:
        problems.append(Problem(location, f"host {parts.hostname!r} is not in allowed_hosts"))
    if port is not None:
        problems.append(Problem(location, "an explicit port is not allowed"))
    if parts.query or parts.fragment:
        problems.append(Problem(location, "query strings and fragments are not allowed"))
    segments = parts.path.split("/")[1:]
    if not parts.path.startswith("/") or any(
        segment in {".", ".."} or not _URL_PATH_SEGMENT.fullmatch(segment) for segment in segments
    ):
        problems.append(
            Problem(
                location,
                "path must be plain segments: letters, digits, '_', '.', '-', no '.' or '..'",
            )
        )
    return problems


def ref_problems(ref: str, location: str) -> list[Problem]:
    """Git ref-format rules the schema pattern cannot express. Full SHAs pass unchanged."""
    if not ref.startswith("refs/"):
        return []
    components = ref.split("/")
    if (
        ".." in ref
        or ref.endswith(".")
        or any(not part or part.startswith(".") or part.endswith(".lock") for part in components)
    ):
        return [Problem(location, f"{ref!r} is not a well-formed Git ref")]
    return []


def path_glob_problems(pattern: str, location: str) -> list[Problem]:
    """Globs stay inside the repository: no '.' or '..' segments."""
    if any(segment in {".", ".."} for segment in pattern.split("/")):
        return [Problem(location, f"{pattern!r} must not contain '.' or '..' segments")]
    return []


def _policy_problems(source: Source, selector: PolicyTagSelector, where: str) -> list[Problem]:
    location = f"{where}.elaboration_ref.policy"
    policy = POLICIES.get(selector.policy)
    if policy is None:
        known = ", ".join(sorted(POLICIES))
        return [Problem(location, f"unknown policy {selector.policy!r}; known policies: {known}")]
    if policy.repository != comparable_url(source.url):
        return [Problem(location, f"{selector.policy!r} applies only to {policy.repository}")]
    return []


def _source_problems(source: Source, allowed_hosts: Collection[str], where: str) -> list[Problem]:
    problems = url_problems(source.url, allowed_hosts, f"{where}.url")
    problems += ref_problems(source.ref, f"{where}.ref")
    if isinstance(source.elaboration_ref, FixedRef):
        problems += ref_problems(source.elaboration_ref.ref, f"{where}.elaboration_ref.ref")

    seen_modules: set[str] = set()
    for index, root in enumerate(source.roots):
        if root.module in seen_modules:
            problems.append(
                Problem(f"{where}.roots[{index}].module", f"{root.module!r} is listed twice")
            )
        seen_modules.add(root.module)
    for index, module in enumerate(source.exclude):
        if not any(module.startswith(f"{root.module}.") for root in source.roots):
            problems.append(
                Problem(f"{where}.exclude[{index}]", f"{module!r} is not inside any of the roots")
            )
    if source.subdirectory is not None:
        problems += path_glob_problems(source.subdirectory, f"{where}.subdirectory")
    for index, pattern in enumerate(source.documents):
        problems += path_glob_problems(pattern, f"{where}.documents[{index}]")

    if isinstance(source.elaboration_ref, PolicyTagSelector):
        problems += _policy_problems(source, source.elaboration_ref, where)

    trust = source.trust
    if trust.policy_url is not None:
        problems += url_problems(trust.policy_url, allowed_hosts, f"{where}.trust.policy_url")
    if trust.execution is Execution.AUDITED_TAGS_ONLY_ISOLATED:
        if trust.head is not HeadHandling.SOURCE_ONLY:
            problems.append(
                Problem(
                    f"{where}.trust.head",
                    "must be source_only when execution is audited_tags_only_isolated",
                )
            )
        if not isinstance(source.elaboration_ref, PolicyTagSelector):
            problems.append(
                Problem(
                    f"{where}.elaboration_ref",
                    "must select policy_eligible_tags when execution is audited_tags_only_isolated",
                )
            )
        if trust.policy_url is None:
            problems.append(
                Problem(
                    f"{where}.trust.policy_url",
                    "is required when execution is audited_tags_only_isolated",
                )
            )
    return problems


def check_registry(registry: Registry) -> list[Problem]:
    """Every cross-field and safety rule, in document order."""
    problems: list[Problem] = []
    first_index_of_id: dict[str, int] = {}
    first_index_of_url: dict[str, int] = {}
    for index, source in enumerate(registry.sources):
        where = f"sources[{index}]"
        if source.id in first_index_of_id:
            problems.append(
                Problem(
                    f"{where}.id",
                    f"{source.id!r} is already used by sources[{first_index_of_id[source.id]}]",
                )
            )
        first_index_of_id.setdefault(source.id, index)
        problems += _source_problems(source, registry.allowed_hosts, where)
        if not any(problem.location == f"{where}.url" for problem in problems):
            key = comparable_url(source.url)
            if key in first_index_of_url:
                problems.append(
                    Problem(
                        f"{where}.url",
                        f"same repository as sources[{first_index_of_url[key]}]",
                    )
                )
            first_index_of_url.setdefault(key, index)
    return problems
