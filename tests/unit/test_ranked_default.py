"""With no search chosen, the ranked lookup is the default once it is ready (ADR 0007)."""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path

from physrag.api.cli import _default_ranked
from physrag.dense.commands import MODELS_CACHE
from physrag.dense.models import TREES, local_path


def _args(tmp_path: Path, **chosen: object) -> argparse.Namespace:
    given = {"rerank": False, "combined": False, "plain": False, "ranked": None, **chosen}
    return argparse.Namespace(index=tmp_path / "index", cache_dir=tmp_path / "cache", **given)


def _index(tmp_path: Path, *files: str) -> None:
    (tmp_path / "index").mkdir()
    manifest = {"files": dict.fromkeys(("records.json", *files), "0" * 64)}
    (tmp_path / "index" / "manifest.json").write_text(json.dumps(manifest), "utf-8")


def _trees(tmp_path: Path) -> Path:
    for file in TREES.files:
        target = local_path(tmp_path / "cache" / MODELS_CACHE, TREES, file)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", "utf-8")
    return tmp_path / "cache" / MODELS_CACHE / TREES.id


def test_the_trees_and_the_larger_vectors_make_it_ranked(tmp_path: Path) -> None:
    _index(tmp_path, "large-vectors.npy")
    folder = _trees(tmp_path)
    args, err = _args(tmp_path), io.StringIO()
    _default_ranked(args, err)
    assert args.ranked == folder
    assert err.getvalue() == ""


def test_without_the_trees_the_search_stays_plain(tmp_path: Path) -> None:
    _index(tmp_path, "large-vectors.npy")
    args = _args(tmp_path)
    _default_ranked(args, io.StringIO())
    assert args.ranked is None


def test_an_index_without_the_larger_vectors_stays_plain_and_says_why(tmp_path: Path) -> None:
    _index(tmp_path)
    _trees(tmp_path)
    args, err = _args(tmp_path), io.StringIO()
    _default_ranked(args, err)
    assert args.ranked is None
    assert "physrag dense download" in err.getvalue()


def test_a_chosen_search_is_kept(tmp_path: Path) -> None:
    _index(tmp_path, "large-vectors.npy")
    _trees(tmp_path)
    for chosen in ({"combined": True}, {"plain": True}, {"rerank": True}):
        args = _args(tmp_path, **chosen)
        _default_ranked(args, io.StringIO())
        assert args.ranked is None
