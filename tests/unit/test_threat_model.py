"""docs/threat-model.md stays honest: a control counts as built only with a test that exists."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TEXT = (ROOT / "docs" / "threat-model.md").read_text(encoding="utf-8")
STATUSES = ("Built", "Partly built", "Planned", "Open")
SUMMARY_ROW = re.compile(r"^\| (T\d{2}) \| ([^|]+?) \| ([^|]+?) \|$", re.MULTILINE)
SECTION = re.compile(r"^### (T\d{2}): (.+)$", re.MULTILINE)
STATUS_LINE = re.compile(r"^- \*\*Status:\*\* (Built|Partly built|Planned|Open)\b", re.MULTILINE)
EVIDENCE_LINE = re.compile(r"^- \*\*Evidence:\*\* (.+)$", re.MULTILINE)
TEST_REFERENCE = re.compile(r"`(tests/[\w/]+\.py)::(\w+)`")


def sections() -> dict[str, tuple[str, str]]:
    """Threat ID -> (title, body), in document order."""
    matches = list(SECTION.finditer(TEXT))
    ends = [match.start() for match in matches[1:]] + [TEXT.find("\n## ", matches[-1].end())]
    return {
        match[1]: (match[2], TEXT[match.end() : end])
        for match, end in zip(matches, ends, strict=True)
    }


def test_threats_are_numbered_without_gaps() -> None:
    ids = list(sections())
    assert ids == [f"T{number:02d}" for number in range(1, len(ids) + 1)]


def test_summary_matches_every_section() -> None:
    summary = {row[1]: (row[2], row[3]) for row in SUMMARY_ROW.finditer(TEXT)}
    detail: dict[str, tuple[str, str]] = {}
    for threat, (title, body) in sections().items():
        status = STATUS_LINE.search(body)
        assert status, f"{threat} has no status line using one of {STATUSES}"
        detail[threat] = (title, status[1])
    assert summary == detail


def test_every_section_states_boundary_threat_control_and_evidence() -> None:
    for threat, (_, body) in sections().items():
        for field in ("Boundary", "Threat", "Control", "Status", "Evidence"):
            assert f"- **{field}:**" in body, f"{threat} lacks {field}"


def test_built_controls_link_to_tests_that_exist() -> None:
    for threat, (_, body) in sections().items():
        evidence = EVIDENCE_LINE.search(body)
        assert evidence is not None
        references = TEST_REFERENCE.findall(evidence[1])
        status = STATUS_LINE.search(body)
        assert status is not None
        if status[1] in {"Built", "Partly built"}:
            assert references, f"{threat} is {status[1]} but links no test"
        else:
            assert evidence[1] == "none yet" or references
        for file, name in references:
            path = ROOT / file
            assert path.is_file(), f"{threat}: {file} does not exist"
            assert f"\ndef {name}(" in path.read_text(encoding="utf-8"), f"{threat}: no {name}"
