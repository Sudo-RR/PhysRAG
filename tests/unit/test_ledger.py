from __future__ import annotations

from pathlib import Path

import pytest

from physrag.resolve.ledger import LedgerCorrupt, TagLedger

REPO = "github.com/example/repo"


def test_first_sighting_is_kept_and_saved(tmp_path: Path) -> None:
    path = tmp_path / "cache" / "tag-ledger.json"
    ledger = TagLedger(path)
    assert ledger.first_seen(REPO, "v1") is None
    ledger.record(REPO, "v1", "a" * 40)
    ledger.record(REPO, "v1", "b" * 40)
    assert ledger.first_seen(REPO, "v1") == "a" * 40
    ledger.save()
    assert TagLedger(path).first_seen(REPO, "v1") == "a" * 40
    assert not path.with_name("tag-ledger.json.tmp").exists()


@pytest.mark.parametrize(
    "content",
    [b"{", b"[]", b'{"repo": []}', b'{"repo": {"v1": 1}}', b"\xff"],
)
def test_corrupt_ledger_is_refused(tmp_path: Path, content: bytes) -> None:
    path = tmp_path / "tag-ledger.json"
    path.write_bytes(content)
    with pytest.raises(LedgerCorrupt):
        TagLedger(path)
