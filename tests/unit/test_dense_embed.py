from __future__ import annotations

import dataclasses
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from physrag.dense import embed
from physrag.dense.embed import Embedder
from physrag.dense.models import ModelError
from support.dense import (
    DIMENSIONS,
    GRAPH,
    WORDS,
    FakeSession,
    tiny_embedder,
    tiny_model,
    tiny_tokenizer,
    write_model_files,
)

TEXTS = [
    "Poisson bracket of observables",
    "Hilbert space",
    "Lorentz boost energy momentum inner product",
    "space",
]


@pytest.mark.parametrize("pooling", ["cls", "mean"])
def test_vectors_are_unit_length_in_order_and_ignore_padding(pooling: Any) -> None:
    batched = tiny_embedder(tiny_model(pooling), batch_size=4).embed(TEXTS)
    alone = tiny_embedder(tiny_model(pooling), batch_size=1).embed(TEXTS)
    assert batched.dtype == np.float32
    assert batched.shape == (len(TEXTS), DIMENSIONS)
    np.testing.assert_allclose(np.linalg.norm(batched, axis=1), 1.0, rtol=1e-6)
    # Padding in a batch changes nothing, so a text's vector does not depend on its batch.
    np.testing.assert_allclose(batched, alone, rtol=1e-6)
    # Order is kept although batches are sorted by length: "space" is closest to itself.
    assert int(np.argmax(batched @ batched[3])) == 3


def test_cls_and_mean_pooling_differ() -> None:
    cls = tiny_embedder(tiny_model("cls")).embed(TEXTS)
    mean = tiny_embedder(tiny_model("mean")).embed(TEXTS)
    assert not np.allclose(cls, mean)


def test_queries_get_the_prefix_and_batches_are_sorted_by_length() -> None:
    session = FakeSession()
    embedder = Embedder(tiny_model(), tiny_tokenizer(), session, max_tokens=64, batch_size=2)
    embedder.embed(["energy"], query=True)
    query = WORDS.index("query") + 3
    assert session.calls[-1]["input_ids"].tolist() == [[2, query, WORDS.index("energy") + 3]]
    session.calls.clear()
    embedder.embed(TEXTS)
    assert [call["input_ids"].shape[0] for call in session.calls] == [2, 2]
    assert session.calls[0]["input_ids"].shape[1] <= session.calls[1]["input_ids"].shape[1]
    assert set(session.calls[0]) == {"input_ids", "attention_mask", "token_type_ids"}


def test_only_the_inputs_the_model_declares_are_fed() -> None:
    session = FakeSession(inputs=("input_ids", "attention_mask"))
    Embedder(tiny_model(), tiny_tokenizer(), session, max_tokens=64).embed(["space"])
    assert set(session.calls[0]) == {"input_ids", "attention_mask"}


def test_texts_are_truncated_to_max_tokens() -> None:
    session = FakeSession()
    Embedder(tiny_model(), tiny_tokenizer(), session, max_tokens=3).embed([" ".join(WORDS)])
    assert session.calls[0]["input_ids"].shape == (1, 3)


def test_output_can_be_written_in_place_with_progress() -> None:
    done: list[int] = []
    out = np.zeros((len(TEXTS), DIMENSIONS), dtype=np.float32)
    result = tiny_embedder(batch_size=3).embed(TEXTS, out=out, progress=done.append)
    assert result is out
    assert done == [3, 1]
    assert tiny_embedder().embed([]).shape == (0, DIMENSIONS)
    with pytest.raises(ModelError, match="out must be float32"):
        tiny_embedder().embed(TEXTS, out=np.zeros((1, DIMENSIONS), dtype=np.float32))
    with pytest.raises(ModelError, match="out must be float32"):
        tiny_embedder().embed(TEXTS, out=np.zeros((len(TEXTS), DIMENSIONS)))  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"max_tokens": 0}, "max_tokens must be between 1 and 512"),
        ({"max_tokens": 513}, "max_tokens must be between 1 and 512"),
        ({"batch_size": 0}, "batch_size must be at least 1"),
        ({"session": FakeSession(inputs=("input_ids",))}, "unexpected model inputs"),
        ({"session": FakeSession(inputs=("input_ids", "attention_mask", "x"))}, "unexpected"),
    ],
)
def test_unusable_settings_and_models_are_refused(kwargs: dict[str, Any], message: str) -> None:
    arguments: dict[str, Any] = {
        "tokenizer": tiny_tokenizer(),
        "session": FakeSession(),
        "max_tokens": 64,
        "batch_size": 1,
    }
    arguments.update(kwargs)
    with pytest.raises(ModelError, match=message):
        Embedder(tiny_model(), **arguments)


def test_a_tokenizer_without_the_pad_token_is_refused() -> None:
    without_pad = dataclasses.replace(tiny_model(), pad_token="<pad>")  # noqa: S106
    with pytest.raises(ModelError, match="has no '<pad>' token"):
        Embedder(without_pad, tiny_tokenizer(), FakeSession(), max_tokens=8)


def test_a_model_returning_the_wrong_shape_is_refused() -> None:
    embedder = Embedder(
        tiny_model(), tiny_tokenizer(), FakeSession(extra_dimension=True), max_tokens=8
    )
    with pytest.raises(ModelError, match="returned shape"):
        embedder.embed(["space"])


class FakeRuntime:
    """Stands in for the ``onnxruntime`` module."""

    GraphOptimizationLevel = SimpleNamespace(ORT_ENABLE_ALL="all")

    def __init__(self) -> None:
        self.sessions: list[dict[str, Any]] = []

    class SessionOptions:
        graph_optimization_level: str | None = None
        intra_op_num_threads: int | None = None

    def InferenceSession(  # mirrors onnxruntime
        self, graph: bytes, *, sess_options: Any, providers: list[str]
    ) -> FakeSession:
        self.sessions.append({"graph": graph, "options": sess_options, "providers": providers})
        return FakeSession()


def test_load_builds_from_checked_bytes_on_the_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = write_model_files(tmp_path)
    runtime = FakeRuntime()
    monkeypatch.setattr(embed, "_onnxruntime", lambda: runtime)
    embedder = embed.load(model, tmp_path, max_tokens=16, batch_size=4, threads=2)
    (session,) = runtime.sessions
    assert session["graph"] == GRAPH
    assert session["providers"] == ["CPUExecutionProvider"]
    assert session["options"].graph_optimization_level == "all"
    assert session["options"].intra_op_num_threads == 2
    assert (embedder.max_tokens, embedder.batch_size) == (16, 4)
    assert embedder.embed(["space"]).shape == (1, DIMENSIONS)

    embed.load(model, tmp_path, max_tokens=16)
    assert runtime.sessions[1]["options"].intra_op_num_threads is None

    (tmp_path / model.id / "model.onnx").write_bytes(b"X" * len(GRAPH))
    with pytest.raises(ModelError, match="does not match its pinned SHA-256"):
        embed.load(model, tmp_path, max_tokens=16)


def test_onnxruntime_is_importable() -> None:
    assert callable(embed._onnxruntime().InferenceSession)


def test_last_token_pooling_reads_each_texts_last_real_token() -> None:
    session = FakeSession()
    embedder = Embedder(tiny_model("last"), tiny_tokenizer(), session, max_tokens=512, batch_size=4)
    batched = embedder.embed(TEXTS)
    alone = tiny_embedder(tiny_model("last"), batch_size=1).embed(TEXTS)
    np.testing.assert_allclose(batched, alone, rtol=1e-6)
    ids, mask = session.calls[0]["input_ids"], session.calls[0]["attention_mask"]
    last = ids[np.arange(len(ids)), mask.sum(axis=1) - 1] % DIMENSIONS
    np.testing.assert_array_equal(np.argmax(batched[np.argsort([len(t) for t in TEXTS])], 1), last)


def test_a_generation_export_gets_positions_an_empty_cache_and_returns_only_states() -> None:
    session = FakeSession(inputs=("input_ids", "attention_mask", "position_ids"), cache_layers=2)
    embedder = Embedder(tiny_model("last"), tiny_tokenizer(), session, max_tokens=512, batch_size=4)
    embedder.embed(TEXTS)
    feed = session.calls[0]
    assert sorted(feed) == sorted(["input_ids", "attention_mask", "position_ids", *session.cache])
    assert feed["past_key_values.0.k"].shape == (len(TEXTS), 2, 0, 3)
    np.testing.assert_array_equal(feed["position_ids"][0], np.arange(feed["input_ids"].shape[1]))
    assert session.asked == [["last_hidden_state"]]
