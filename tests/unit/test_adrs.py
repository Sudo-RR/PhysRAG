"""The architecture decision records in docs/adr follow the format its README sets out."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ADR_DIR = Path(__file__).resolve().parents[2] / "docs" / "adr"
FILE_NAME = re.compile(r"^(\d{4})-[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
STATUS = r"Proposed|Accepted|Rejected|Superseded by ADR \d{4}"
HEADER = re.compile(
    r"\A# ADR (?P<number>\d{4}): (?P<title>[^\n]+)\n\n"
    rf"- \*\*Status:\*\* (?P<status>{STATUS})\n"
    r"- \*\*Date:\*\* \d{4}-\d{2}-\d{2}\n"
    r"- \*\*Deciders:\*\* [^\n]+\n"
    r"- \*\*Drafted by:\*\* [^\n]+\n"
    r"- \*\*Specification:\*\* [^\n]+\n\n"
)
SECTIONS = ("## Context", "## Decision", "## Options considered", "## Consequences")
INDEX_ROW = re.compile(
    r"^\| \[(?P<number>\d{4})\]\((?P<file>[^)]+)\) \| (?P<title>[^|]+?) "
    rf"\| (?P<status>{STATUS}) \|$",
    re.MULTILINE,
)


def adr_files() -> list[Path]:
    return sorted(path for path in ADR_DIR.glob("*.md") if path.name != "README.md")


@pytest.mark.parametrize("path", adr_files(), ids=lambda path: path.name)
def test_adr_has_the_header_and_sections_in_order(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    name = FILE_NAME.match(path.name)
    assert name, f"{path.name} is not named NNNN-short-title.md"
    header = HEADER.match(text)
    assert header, f"{path.name} does not start with the header in docs/adr/README.md"
    assert header["number"] == name[1]
    positions = [text.find(f"\n{section}\n") for section in SECTIONS]
    assert -1 not in positions, f"{path.name} lacks one of {SECTIONS}"
    assert positions == sorted(positions), f"{path.name} has its sections out of order"


def test_adrs_are_numbered_without_gaps() -> None:
    numbers = [int(path.name[:4]) for path in adr_files()]
    assert numbers == list(range(1, len(numbers) + 1))


def test_index_lists_every_adr_with_its_title_and_status() -> None:
    index = {
        row["file"]: (row["number"], row["title"], row["status"])
        for row in INDEX_ROW.finditer((ADR_DIR / "README.md").read_text(encoding="utf-8"))
    }
    expected: dict[str, tuple[str, str, str]] = {}
    for path in adr_files():
        header = HEADER.match(path.read_text(encoding="utf-8"))
        assert header is not None
        expected[path.name] = (header["number"], header["title"], header["status"])
    assert index == expected
