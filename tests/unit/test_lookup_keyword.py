"""The combined search: keyword and meaning joined, then re-ranked."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from physrag.api.cli import main
from physrag.dense.index import DenseIndex
from physrag.dense.models import RERANK_MODEL
from physrag.lookup import engine
from physrag.lookup.engine import COMBINED_RERANK_DEPTH
from physrag.lookup.keyword import DEPTH, KeywordIndex, fuse
from physrag.mcp.lookup import lookup_tool
from support.lookup import Models, World, live_store, make_world, service_for

ROWS = [
    (3, "LorentzGroup.boost", "A boost along an axis."),
    (5, "Energy.total", "The boost of an energy: ∑ i, p i ⊢ E"),
    (9, "Nat.add_comm", "theorem add_comm (a b : Nat) : a + b = b + a"),
]


@pytest.fixture
def world(tmp_path: Path) -> World:
    return make_world(tmp_path)


def test_a_name_counts_more_than_the_text_and_symbols_count() -> None:
    index = KeywordIndex(ROWS)
    assert index.best("boost") == [3, 5]
    assert index.best("⊢") == [5]
    assert index.best("nat.add_comm")[0] == 9
    assert index.best("quaternion") == []


@pytest.mark.parametrize(
    "query", ['"', "a OR", "NEAR(x", "name:boost*", "()", "-", "'; DROP TABLE d"]
)
def test_a_query_is_never_read_as_query_syntax(query: str) -> None:
    KeywordIndex(ROWS).best(query)


def test_the_longest_query_of_different_words_is_answered() -> None:
    query = " ".join(f"{n}" for n in range(1000))[:1000]
    assert KeywordIndex(ROWS).best(f"{query[:990]} boost") == [3, 5]


def test_fusion_prefers_rows_both_rankings_hold() -> None:
    assert fuse([1, 2, 3], [4, 3]) == [3, 1, 4, 2]
    assert len(fuse(range(DEPTH), range(DEPTH, 2 * DEPTH))) == DEPTH


def test_a_combined_search_finds_and_reorders_keyword_hits(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = Models(world, monkeypatch)
    store = live_store(world, world.root / "store")
    service = service_for(world, store.root, combined=True)
    answer = json.loads(lookup_tool(service).call({"query": "Lorentz boost"}))
    assert (answer["mode"], answer["reranker"]) == ("words", RERANK_MODEL)
    assert answer["groups"][0]["hits"][0]["name"] == "Mechanics.boost"
    index = DenseIndex(world.index)
    names = {str(row[4]) for row in index.rows}
    for group in answer["groups"]:
        assert len(group["hits"]) <= 2
        assert all(hit["name"] in names and -1.01 <= hit["score"] <= 1.01 for hit in group["hits"])
    models.rerankers.clear()
    exact = json.loads(lookup_tool(service).call({"query": "Mechanics.boost"}))
    assert (exact["mode"], exact["reranker"]) == ("exact", None)
    assert COMBINED_RERANK_DEPTH == 20


def test_a_hit_only_the_keyword_search_finds_has_its_similarity(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    Models(world, monkeypatch)
    plain = service_for(world, world.index).answer(
        "energy boost def theorem", mathematics=False, per_library=50
    )
    known = {hit["name"]: hit["score"] for hit in plain["groups"][0]["hits"]}
    monkeypatch.setattr(engine, "DEPTH", 1)  # the search by meaning gives one hit
    joined = service_for(world, world.index, combined=True).answer(
        "energy boost def theorem", mathematics=False, per_library=50
    )
    found = {hit["name"]: hit["score"] for hit in joined["groups"][0]["hits"]}
    assert len(found) > 1
    assert found == pytest.approx({name: known[name] for name in found}, abs=1e-5)


def test_the_command_takes_one_way_of_reranking(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    Models(world, monkeypatch)
    options = ["--config", str(world.config), "--order", str(world.order)]
    options += ["--cache-dir", str(world.root / "cache"), "--index", str(world.index)]
    assert main(["lookup", "Lorentz boost", "--combined", *options]) == 0
    assert f"Re-ranked by {RERANK_MODEL}." in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["lookup", "Lorentz boost", "--combined", "--rerank", *options])
