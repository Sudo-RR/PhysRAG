from __future__ import annotations

import hashlib
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from physrag.dense import commands as dense_commands
from physrag.dense import embed, rerank
from physrag.dense.commands import LazyReranker
from physrag.dense.models import (
    DESCRIPTIONS,
    MODELS,
    RERANK_MODEL,
    RERANKERS,
    TREES,
    ModelError,
    ModelFile,
    RerankerModel,
    local_path,
    pinned,
)
from physrag.dense.rerank import Reranker
from support.dense import (
    FakeCrossSession,
    tiny_pair_tokenizer,
    tiny_reranker,
    tiny_reranker_model,
)

GRAPH = b"not really a cross-encoder"


def test_the_reranker_is_pinned_to_checked_files() -> None:
    model = RERANKERS[RERANK_MODEL]
    assert model.id == RERANK_MODEL == "gte-reranker-modernbert-base"
    assert model.repository == "Alibaba-NLP/gte-reranker-modernbert-base"
    assert re.fullmatch(r"[0-9a-f]{40}", model.revision)
    assert model.licence == "Apache-2.0"
    assert model.max_tokens == 512
    assert model.files == (model.onnx, model.tokenizer)
    assert (model.onnx.path, model.tokenizer.path) == ("onnx/model.onnx", "tokenizer.json")
    for file in model.files:
        assert re.fullmatch(r"[0-9a-f]{64}", file.sha256)
        assert model.url(file) == (
            f"https://huggingface.co/{model.repository}/resolve/{model.revision}/{file.path}"
        )
    assert pinned() == {**MODELS, **RERANKERS, DESCRIPTIONS.id: DESCRIPTIONS, TREES.id: TREES}
    assert TREES.repository == "RithwikR/physrag-ranked-trees"
    assert re.fullmatch(r"[0-9a-f]{40}", TREES.revision)
    for file in TREES.files:
        assert re.fullmatch(r"[0-9a-f]{64}", file.sha256)
        assert TREES.url(file) == (
            f"https://huggingface.co/{TREES.repository}/resolve/{TREES.revision}/{file.path}"
        )
    assert not set(MODELS) & set(RERANKERS)


def test_pairs_are_scored_one_at_a_time_unpadded() -> None:
    session = FakeCrossSession()
    reranker = Reranker(tiny_reranker_model(), tiny_pair_tokenizer(), session)
    texts = ["Lorentz boost energy", "Hilbert space", "a boost", ""]
    assert reranker.scores("energy of a Lorentz boost", texts) == [3.0, 0.0, 1.0, 0.0]
    assert len(session.calls) == len(texts)
    for call in session.calls:
        assert set(call) == {"input_ids", "attention_mask", "token_type_ids"}
        assert call["input_ids"].shape[0] == 1
        assert call["input_ids"].dtype == np.int64
        assert call["attention_mask"].all()
    assert reranker.scores("anything", []) == []


def test_a_long_pair_is_cut_from_the_longer_text_first() -> None:
    session = FakeCrossSession()
    reranker = Reranker(tiny_reranker_model(max_tokens=8), tiny_pair_tokenizer(), session)
    reranker.scores("lorentz boost", ["energy " * 50])
    ids = session.calls[0]["input_ids"][0]
    types = session.calls[0]["token_type_ids"][0]
    assert len(ids) == 8
    # [CLS] lorentz boost [CLS] keep type 0; only the long text lost tokens.
    assert list(types).count(0) == 4


def test_a_model_without_token_types_is_fed_without_them() -> None:
    session = FakeCrossSession(inputs=("input_ids", "attention_mask"))
    reranker = Reranker(tiny_reranker_model(), tiny_pair_tokenizer(), session)
    reranker.scores("boost", ["boost"])
    assert set(session.calls[0]) == {"input_ids", "attention_mask"}


@pytest.mark.parametrize(
    "inputs",
    [("input_ids", "attention_mask", "pixel_values"), ("input_ids",)],
)
def test_unexpected_model_inputs_are_refused(inputs: tuple[str, ...]) -> None:
    with pytest.raises(ModelError, match="tiny-rerank: unexpected model inputs"):
        Reranker(tiny_reranker_model(), tiny_pair_tokenizer(), FakeCrossSession(inputs))


@pytest.mark.parametrize(
    ("output", "message"),
    [
        (np.zeros((1, 2), np.float32), r"returned shape \(1, 2\); expected \(1, 1\)"),
        (np.zeros((1,), np.float32), r"returned shape \(1,\)"),
        (np.array([[np.nan]], np.float32), "not finite"),
        (np.array([[np.inf]], np.float32), "not finite"),
    ],
)
def test_a_bad_output_is_an_error(output: Any, message: str) -> None:
    session = FakeCrossSession(output=output)
    reranker = Reranker(tiny_reranker_model(), tiny_pair_tokenizer(), session)
    with pytest.raises(ModelError, match=message):
        reranker.scores("boost", ["boost"])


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
    ) -> FakeCrossSession:
        self.sessions.append({"graph": graph, "options": sess_options, "providers": providers})
        return FakeCrossSession()


def write_reranker_files(models_dir: Path) -> RerankerModel:
    tokenizer = tiny_pair_tokenizer().to_str().encode()
    model = tiny_reranker_model(
        onnx=ModelFile("onnx/model.onnx", len(GRAPH), hashlib.sha256(GRAPH).hexdigest()),
        tokenizer=ModelFile(
            "tokenizer.json", len(tokenizer), hashlib.sha256(tokenizer).hexdigest()
        ),
    )
    for file, data in ((model.onnx, GRAPH), (model.tokenizer, tokenizer)):
        path = local_path(models_dir, model, file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return model


def test_load_builds_from_checked_bytes_on_the_cpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = write_reranker_files(tmp_path)
    runtime = FakeRuntime()
    monkeypatch.setattr(embed, "_onnxruntime", lambda: runtime)
    reranker = rerank.load(model, tmp_path, threads=3)
    (session,) = runtime.sessions
    assert session["graph"] == GRAPH
    assert session["providers"] == ["CPUExecutionProvider"]
    assert session["options"].graph_optimization_level == "all"
    assert session["options"].intra_op_num_threads == 3
    assert reranker.model == model
    assert reranker.scores("lorentz boost", ["a lorentz boost", "space"]) == [2.0, 0.0]

    rerank.load(model, tmp_path)
    assert runtime.sessions[1]["options"].intra_op_num_threads is None

    (tmp_path / model.id / "model.onnx").write_bytes(b"X" * len(GRAPH))
    with pytest.raises(ModelError, match="does not match its pinned SHA-256"):
        rerank.load(model, tmp_path)
    (tmp_path / model.id / "model.onnx").unlink()
    with pytest.raises(ModelError, match="is missing; fetch the model first"):
        rerank.load(model, tmp_path)


def test_the_lazy_reranker_loads_the_pinned_model_once_on_first_use(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loaded: list[tuple[str, Path, int | None]] = []

    def load(model: RerankerModel, models_dir: Path, threads: int | None) -> Reranker:
        loaded.append((model.id, models_dir, threads))
        return tiny_reranker()

    monkeypatch.setattr(dense_commands, "load_reranker", load)
    lazy = LazyReranker(threads=2, cache_dir=tmp_path)
    assert lazy.model == RERANKERS[RERANK_MODEL]
    assert loaded == []
    assert lazy.scores("boost", ["boost", "space"]) == [1.0, 0.0]
    assert lazy.scores("space", ["space"]) == [1.0]
    assert loaded == [(RERANK_MODEL, tmp_path / "models", 2)]


def test_load_reranker_loads_from_the_models_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: list[tuple[RerankerModel, Path, int | None]] = []
    monkeypatch.setattr(
        rerank,
        "load",
        lambda model, models_dir, *, threads: called.append((model, models_dir, threads)),
    )
    dense_commands.load_reranker(RERANKERS[RERANK_MODEL], tmp_path, 4)
    assert called == [(RERANKERS[RERANK_MODEL], tmp_path, 4)]


def test_physrag_dense_fetch_accepts_the_reranker() -> None:
    from physrag.api.cli import build_parser

    args = build_parser().parse_args(["dense", "fetch", "--model", RERANK_MODEL])
    assert args.model == [RERANK_MODEL]
