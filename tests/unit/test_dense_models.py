from __future__ import annotations

import contextlib
import hashlib
import io
import re
import urllib.request
from collections.abc import Iterator
from http.client import HTTPMessage
from pathlib import Path
from typing import IO

import pytest

from physrag.dense import models
from physrag.dense.models import (
    MODELS,
    EmbeddingModel,
    ModelError,
    ModelFile,
    fetch,
    local_path,
    open_https,
    read_verified,
)
from support.dense import tiny_model

GRAPH = b"graph bytes " * 100
TOKENIZER = b'{"tokenizer": true}'


def pinned() -> EmbeddingModel:
    return tiny_model(
        onnx=ModelFile("onnx/model.onnx", len(GRAPH), hashlib.sha256(GRAPH).hexdigest()),
        tokenizer=ModelFile(
            "tokenizer.json", len(TOKENIZER), hashlib.sha256(TOKENIZER).hexdigest()
        ),
    )


class Server:
    """Serves bytes by URL and records what was asked for."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.requested: list[str] = []

    @contextlib.contextmanager
    def __call__(self, url: str) -> Iterator[IO[bytes]]:
        self.requested.append(url)
        yield io.BytesIO(self.files[url])


def serving(model: EmbeddingModel, graph: bytes = GRAPH, tokenizer: bytes = TOKENIZER) -> Server:
    return Server({model.url(model.onnx): graph, model.url(model.tokenizer): tokenizer})


# --- the pins ----------------------------------------------------------------------------


@pytest.mark.parametrize("model", list(MODELS.values()), ids=list(MODELS))
def test_every_model_is_pinned_to_checked_files(model: EmbeddingModel) -> None:
    assert re.fullmatch(r"[0-9a-f]{40}", model.revision)
    assert model.licence in {"Apache-2.0", "MIT"}
    assert model.onnx.path.endswith(".onnx")
    assert model.tokenizer.path == "tokenizer.json"
    for file in model.files:
        assert re.fullmatch(r"[0-9a-f]{64}", file.sha256)
        assert file.size > 0
        assert model.url(file) == (
            f"https://huggingface.co/{model.repository}/resolve/{model.revision}/{file.path}"
        )
    assert model.pooling in {"cls", "mean", "last"}
    assert model.dimensions in {384, 768, 1024}


def test_the_fingerprint_names_everything_that_shapes_a_vector() -> None:
    model = MODELS["bge-small-en-v1.5"]
    assert model.fingerprint() == {
        "id": "bge-small-en-v1.5",
        "repository": "BAAI/bge-small-en-v1.5",
        "revision": "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
        "licence": "MIT",
        "files": {
            "onnx/model.onnx": "sha256:"
            "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
            "tokenizer.json": "sha256:"
            "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
        },
        "dimensions": 384,
        "pooling": "cls",
        "query_prefix": "Represent this sentence for searching relevant passages: ",
        "document_prefix": "",
    }


# --- fetching ----------------------------------------------------------------------------


def test_files_are_fetched_checked_and_kept_flat(tmp_path: Path) -> None:
    model = pinned()
    server = serving(model)
    seen: list[tuple[str, str]] = []
    directory = fetch(
        model,
        tmp_path,
        opener=server,
        progress=lambda file, status: seen.append((file.path, status)),
    )
    assert directory == tmp_path / "tiny-test"
    assert (directory / "model.onnx").read_bytes() == GRAPH
    assert (directory / "tokenizer.json").read_bytes() == TOKENIZER
    assert sorted(path.name for path in directory.iterdir()) == ["model.onnx", "tokenizer.json"]
    assert seen == [("onnx/model.onnx", "fetched"), ("tokenizer.json", "fetched")]

    seen.clear()
    fetch(
        model,
        tmp_path,
        opener=server,
        progress=lambda file, status: seen.append((file.path, status)),
    )
    assert seen == [("onnx/model.onnx", "present"), ("tokenizer.json", "present")]
    assert len(server.requested) == 2

    (directory / "model.onnx").write_bytes(b"x" * len(GRAPH))
    fetch(model, tmp_path, opener=server)
    assert (directory / "model.onnx").read_bytes() == GRAPH
    assert len(server.requested) == 3


@pytest.mark.parametrize(
    ("graph", "message"),
    [
        (GRAPH + b"!", "more than"),
        (GRAPH[:-1], "bytes; expected"),
        (b"X" + GRAPH[1:], "does not match its pinned SHA-256"),
    ],
)
def test_wrong_downloads_are_refused_and_never_kept(
    tmp_path: Path, graph: bytes, message: str
) -> None:
    model = pinned()
    with pytest.raises(ModelError, match=message):
        fetch(model, tmp_path, opener=serving(model, graph=graph))
    assert list((tmp_path / "tiny-test").iterdir()) == []


def test_read_verified_checks_size_and_digest(tmp_path: Path) -> None:
    model = pinned()
    path = local_path(tmp_path, model, model.onnx)
    with pytest.raises(ModelError, match="is missing; fetch the model first"):
        read_verified(path, model.onnx)
    path.parent.mkdir(parents=True)
    path.write_bytes(GRAPH[:-1])
    with pytest.raises(ModelError, match="bytes; expected"):
        read_verified(path, model.onnx)
    path.write_bytes(b"X" + GRAPH[1:])
    with pytest.raises(ModelError, match="does not match its pinned SHA-256"):
        read_verified(path, model.onnx)
    path.write_bytes(GRAPH)
    assert read_verified(path, model.onnx) == GRAPH


def test_only_https_is_opened_or_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ModelError, match="not HTTPS"):
        open_https("file:///etc/passwd")
    handler = models._HttpsOnlyRedirect()
    request = urllib.request.Request("https://huggingface.co/a")
    with pytest.raises(ModelError, match="refused a redirect"):
        handler.redirect_request(request, io.BytesIO(), 302, "Found", HTTPMessage(), "http://x/a")
    followed = handler.redirect_request(
        request, io.BytesIO(), 302, "Found", HTTPMessage(), "https://cdn.example/a"
    )
    assert followed is not None
    assert followed.full_url == "https://cdn.example/a"

    opened: list[tuple[str, float]] = []

    class Opener:
        def open(self, url: str, timeout: float) -> IO[bytes]:
            opened.append((url, timeout))
            return io.BytesIO(b"body")

    def build_opener(*handlers: object) -> Opener:
        assert handlers == (models._HttpsOnlyRedirect,)
        return Opener()

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)
    with open_https("https://huggingface.co/a") as response:
        assert response.read() == b"body"
    assert opened == [("https://huggingface.co/a", 60)]
