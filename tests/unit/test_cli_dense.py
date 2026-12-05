from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any

import pytest
import yaml

import physrag.dense
from physrag.api.cli import build_parser, dense_command, main
from physrag.dense import commands, embed
from physrag.dense.embed import Embedder
from physrag.dense.models import MODELS, EmbeddingModel, ModelError
from physrag.registry.urls import comparable_url
from support.benchmark import registry_document, source_entry
from support.dense import (
    EXAMPLE_URL,
    GRAPH,
    SECOND_URL,
    DenseSources,
    FakeSession,
    tiny_embedder,
    write_model_files,
)

Loaded = tuple[str, int, int, int | None]


class Dense:
    """The CLI against two local sources, with the tiny model registered as ``tiny-test``."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.sources = DenseSources(root / "remotes")
        self.cache_dir = root / "cache"
        self.config = root / "sources.yaml"
        document = registry_document(
            source_entry("example", EXAMPLE_URL, "Example"),
            source_entry("second", SECOND_URL, "Second"),
        )
        self.config.write_text(yaml.safe_dump(document), encoding="utf-8")
        self.model = write_model_files(root / "pinned")
        monkeypatch.setitem(MODELS, self.model.id, self.model)
        self.loaded: list[Loaded] = []

        def load(
            model: EmbeddingModel,
            models_dir: Path,
            max_tokens: int,
            batch_size: int,
            threads: int | None,
        ) -> Embedder:
            assert models_dir == self.cache_dir / "models"
            self.loaded.append((model.id, max_tokens, batch_size, threads))
            return tiny_embedder(model, max_tokens=max_tokens, batch_size=batch_size)

        monkeypatch.setattr(commands, "load_embedder", load)

    def run(self, *arguments: str) -> tuple[int, str]:
        argv = ["dense", *arguments, "--cache-dir", str(self.cache_dir)]
        out = io.StringIO()
        url_map = {
            comparable_url(EXAMPLE_URL): self.sources.example.url,
            comparable_url(SECOND_URL): self.sources.second.url,
        }
        code = dense_command(
            build_parser().parse_args(argv), out, protocols=("file",), url_map=url_map
        )
        return code, out.getvalue()

    def index(self, out_dir: Path, *extra: str) -> tuple[int, str]:
        config = str(self.config)
        return self.run(
            "index", "--model", "tiny-test", "--out", str(out_dir), "--config", config, *extra
        )

    def search(self, index: Path, *extra: str) -> tuple[int, str]:
        return self.run("search", "--index", str(index), *extra)

    def queries(self, *queries: dict[str, Any]) -> Path:
        path = self.root / "queries.yaml"
        document = {
            "schema_version": 1,
            "id": "unit",
            "purpose": "smoke",
            "queries": [
                {"id": f"q{number}", "origin": "unit test", **query}
                for number, query in enumerate(queries, start=1)
            ],
        }
        path.write_text(yaml.safe_dump(document), encoding="utf-8")
        return path


@pytest.fixture
def dense(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dense:
    return Dense(tmp_path, monkeypatch)


@pytest.fixture
def indexed(dense: Dense) -> Path:
    path = dense.root / "index"
    code, output = dense.index(path)
    assert code == 0, output
    return path


# --- fetch -------------------------------------------------------------------------------


def test_fetch_downloads_and_checks_the_pinned_files(
    dense: Dense, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = dense.model
    served = {
        model.url(model.onnx): GRAPH,
        model.url(model.tokenizer): (
            dense.root / "pinned" / "tiny-test" / "tokenizer.json"
        ).read_bytes(),
    }

    @contextlib.contextmanager
    def serve(url: str) -> Iterator[IO[bytes]]:
        yield io.BytesIO(served[url])

    monkeypatch.setattr(commands, "open_https", serve)
    code, output = dense.run("fetch", "--model", "tiny-test")
    assert code == 0, output
    assert output.splitlines() == [
        f"tiny-test (Apache-2.0) at example/tiny@{'0' * 12}",
        f"  onnx/model.onnx: fetched, {len(GRAPH)} bytes, sha256 {model.onnx.sha256[:12]}…",
        f"  tokenizer.json: fetched, {model.tokenizer.size} bytes, sha256 "
        f"{model.tokenizer.sha256[:12]}…",
        f"  in {(dense.cache_dir / 'models' / 'tiny-test').as_posix()}",
    ]

    (dense.cache_dir / "models" / "tiny-test" / "model.onnx").unlink()
    served[model.url(model.onnx)] = b"X" * len(GRAPH)
    code, output = dense.run("fetch", "--model", "tiny-test")
    last = output.splitlines()[-1]
    assert code == 1
    assert last == f"error: {model.url(model.onnx)} does not match its pinned SHA-256"


# --- index -------------------------------------------------------------------------------


def test_index_reports_what_it_embedded(dense: Dense) -> None:
    path = dense.root / "index"
    code, output = dense.index(path, "--max-tokens", "48", "--batch-size", "2", "--threads", "3")
    assert code == 0, output
    assert dense.loaded == [("tiny-test", 48, 2, 3)]
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["parameters"]["max_tokens"] == 48
    example, second = dense.sources.example.head()[:12], dense.sources.second.head()[:12]
    lines = output.splitlines()
    assert lines[0] == "Indexing example, second with tiny-test."
    assert [line.split(" (")[0] for line in lines[1:4]] == [
        "  embedded 2 of 5",
        "  embedded 4 of 5",
        "  embedded 5 of 5",
    ]
    assert lines[4:6] == [
        f"example: {example}, 3 file(s), 5 declaration(s), 1 skipped",
        f"second: {second}, 1 file(s), 0 declaration(s), 0 skipped",
    ]
    assert lines[6].startswith(f"Wrote {path.as_posix()}: 5 vectors of 32 dimensions, ")
    assert lines[7] == f"digest {manifest['digest']}"


def test_index_can_name_sources_and_pins(dense: Dense) -> None:
    path = dense.root / "index"
    head = dense.sources.example.head()
    code, output = dense.index(path, "--source", "example", "--at", f"example={head}")
    assert code == 0, output
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    assert [(corpus["source"], corpus["commit"]) for corpus in manifest["corpus"]] == [
        ("example", head)
    ]
    assert dense.loaded == [("tiny-test", 512, 1, None)]
    assert manifest["parameters"]["sample"] is None


def test_index_can_embed_a_sample(dense: Dense) -> None:
    path = dense.root / "index"
    code, output = dense.index(path, "--sample", "2")
    assert code == 0, output
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["count"] == 2
    assert manifest["parameters"]["sample"]["per_source"] == 2
    example = dense.sources.example.head()[:12]
    second = dense.sources.second.head()[:12]
    assert [line for line in output.splitlines() if line.startswith(("example", "second"))] == [
        f"example: {example}, 3 file(s), 5 declaration(s), 2 sampled, 1 skipped",
        f"second: {second}, 1 file(s), 0 declaration(s), 0 skipped",
    ]
    # A report from a sampled index says so, so it is never read as the whole corpus.
    out_path = dense.root / "runs" / "sampled.json"
    queries = dense.queries({"text": "Poisson bracket"})
    code, output = dense.search(path, "--queries", str(queries), "--out", str(out_path))
    assert code == 0, output
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["index"]["sample"] == manifest["parameters"]["sample"]


def test_index_refuses_bad_arguments(dense: Dense) -> None:
    path = dense.root / "index"
    unknown = (2, "--source nowhere: no enabled source has that ID\n")
    assert dense.index(path, "--source", "nowhere") == unknown
    code, output = dense.index(path, "--at", "example=main")
    assert code == 2
    assert output.startswith("--at 'example=main': expected ID=COMMIT")
    dense.config.write_text("sources: [", encoding="utf-8")
    code, output = dense.index(path)
    assert (code, output.splitlines()[0]) == (1, f"{dense.config.as_posix()}: invalid")
    assert not path.exists()
    assert dense.loaded == []


def test_index_reports_model_and_build_errors(
    dense: Dense, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = dense.root / "index"
    path.mkdir()
    code, output = dense.index(path)
    assert (code, output.splitlines()[-1]) == (1, f"error: {path.as_posix()} already exists")

    def missing(*_: object) -> Embedder:
        raise ModelError("model.onnx is missing; fetch the model first")

    monkeypatch.setattr(commands, "load_embedder", missing)
    expected = (1, "error: model.onnx is missing; fetch the model first\n")
    assert dense.index(dense.root / "other") == expected


# --- search ------------------------------------------------------------------------------


def test_search_prints_the_hits_for_a_text(dense: Dense, indexed: Path) -> None:
    code, output = dense.search(indexed, "--text", "Poisson bracket", "-k", "2")
    assert code == 0, output
    lines = output.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("  1  0.")
    assert lines[0].endswith("example  def Mechanics.poissonBracket  Example/Mechanics.lean:4")
    assert dense.loaded[-1] == ("tiny-test", 512, 1, None)

    assert dense.search(indexed, "--text", "x", "--source", "second") == (0, "No results.\n")
    assert dense.search(indexed, "--text", "x", "--source", "elsewhere") == (
        1,
        "error: --source elsewhere: not in this index\n",
    )


def test_search_runs_a_query_set_and_writes_a_report(dense: Dense, indexed: Path) -> None:
    queries = dense.queries(
        {"text": "Poisson bracket"},
        {"text": "Hilbert space inner product", "sources": ["second"]},
    )
    out_path = dense.root / "runs" / "dense.json"
    code, output = dense.search(
        indexed, "--queries", str(queries), "--out", str(out_path), "-k", "3", "--verify",
        "--threads", "2",
    )  # fmt: skip
    assert code == 0, output
    report = json.loads(out_path.read_text(encoding="utf-8"))
    manifest = json.loads((indexed / "manifest.json").read_text(encoding="utf-8"))
    assert report["kind"] == "dense-run"
    assert report["index"] == {
        "digest": manifest["digest"],
        "model": "tiny-test",
        "representation": {"id": "declaration-text", "version": 1},
        "count": 5,
        "sample": None,
        "corpus": [
            {"source": "example", "commit": dense.sources.example.head()},
            {"source": "second", "commit": dense.sources.second.head()},
        ],
    }
    assert report["parameters"] == {"k": 3}
    assert report["queries"]["count"] == 2
    first, second = report["results"]
    assert len(first["hits"]) == 3
    best = first["hits"][0]
    assert {key: best[key] for key in ("rank", "source", "path", "line", "kind", "name")} == {
        "rank": 1,
        "source": "example",
        "path": "Example/Mechanics.lean",
        "line": 4,
        "kind": "def",
        "name": "Mechanics.poissonBracket",
    }
    assert 0 < best["score"] <= 1
    assert second == {"query": "q2", "hits": []}
    taken = report["measurements"]
    assert taken["verified"] is True
    assert set(taken["latency_ms"]) == {"p50", "p95", "max"}
    assert dense.loaded[-1] == ("tiny-test", 512, 1, 2)
    lines = output.splitlines()
    assert lines[0] == (
        f"Ran 2 smoke query(s) against 5 vectors (tiny-test); wrote {out_path.as_posix()}."
    )
    assert lines[1].startswith("Opened in ")
    assert lines[2].startswith("Latency per query: p50 ")
    assert lines[3] == f"digest {report['digest']}"


def test_search_refuses_bad_arguments(dense: Dense, indexed: Path) -> None:
    queries = str(dense.queries({"text": "space"}))
    out = str(dense.root / "out.json")
    assert dense.search(indexed, "--text", "x", "--out", out) == (
        2,
        "--out goes with --queries; --text prints its hits\n",
    )
    refused = (2, "--queries needs --out, and takes its sources from each query\n")
    assert dense.search(indexed, "--queries", queries) == refused
    assert dense.search(indexed, "--queries", queries, "--out", out, "--source", "x") == refused
    Path(queries).write_text("queries: [", encoding="utf-8")
    code, output = dense.search(indexed, "--queries", queries, "--out", out)
    assert (code, output.splitlines()[0]) == (1, f"{Path(queries).as_posix()}: invalid")
    assert not Path(out).exists()


def test_search_reports_index_and_model_errors(
    dense: Dense, indexed: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    queries = str(dense.queries({"text": "space"}))
    out = str(dense.root / "out.json")
    missing = dense.root / "missing"
    unreadable = f"error: {missing.as_posix()} is not a readable index"
    code, output = dense.search(missing, "--text", "x")
    assert (code, output.startswith(unreadable)) == (1, True)
    code, output = dense.search(missing, "--queries", queries, "--out", out)
    assert (code, output.startswith(unreadable)) == (1, True)

    lacking = (1, f"error: {indexed.as_posix()} was built with a model this version lacks\n")
    monkeypatch.setitem(MODELS, "tiny-test", dataclasses.replace(dense.model, revision="1" * 40))
    assert dense.search(indexed, "--text", "x") == lacking
    monkeypatch.delitem(MODELS, "tiny-test")
    assert dense.search(indexed, "--text", "x") == lacking
    assert not Path(out).exists()


# --- helpers -----------------------------------------------------------------------------


def test_progress_is_shown_in_twentieths() -> None:
    out = io.StringIO()
    report = commands._progress(out)
    for done in range(1, 101):
        report(done, 100)
    lines = out.getvalue().splitlines()
    assert [line.split(" (")[0] for line in lines] == [
        f"  embedded {done} of 100" for done in range(5, 101, 5)
    ]


def test_the_real_loader_checks_the_files_it_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = write_model_files(tmp_path)
    sessions: list[bytes] = []

    class Runtime:
        GraphOptimizationLevel = type("Levels", (), {"ORT_ENABLE_ALL": "all"})
        SessionOptions = type("Options", (), {})

        def InferenceSession(self, graph: bytes, **_: object) -> FakeSession:  # onnxruntime's name
            sessions.append(graph)
            return FakeSession()

    monkeypatch.setattr(embed, "_onnxruntime", Runtime)
    embedder = commands.load_embedder(model, tmp_path, 16, 4, None)
    assert (embedder.max_tokens, embedder.batch_size, sessions) == (16, 4, [GRAPH])


# --- the command line --------------------------------------------------------------------


def test_dense_needs_its_extra(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delattr(physrag.dense, "commands", raising=False)
    monkeypatch.setitem(sys.modules, "physrag.dense.commands", None)
    assert main(["dense", "fetch", "--model", "bge-small-en-v1.5"]) == 2
    assert capsys.readouterr().out == (
        "physrag dense needs the dense extra; physrag.dense.commands is missing. "
        "Install it with: uv sync --extra dense\n"
    )


@pytest.mark.parametrize(
    "arguments",
    [
        ["dense", "search", "--index", "x", "--text", "y", "-k", "0"],
        ["dense", "index", "--model", "bge-small-en-v1.5", "--out", "x", "--sample", "0"],
    ],
)
def test_counts_must_be_positive(arguments: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(arguments)
    assert exit_info.value.code == 2
    assert "expected a positive whole number, not 0" in capsys.readouterr().err


def test_models_are_chosen_by_name(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["dense", "fetch", "--model", "unknown"])
    error = capsys.readouterr().err
    assert "bge-small-en-v1.5" in error
    assert "jina-embeddings-v2-base-code" in error
