"""A tiny tokenizer and a fake ONNX session, so the dense prototype runs without a model.

The session returns bag-of-words states: each real token's state is the one-hot vector of
its ID, the first token's state is the sum over every real token, and padding states are
large, so pooling that fails to mask padding gives visibly wrong vectors.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import numpy as np
import yaml
from numpy.typing import NDArray
from tokenizers import Tokenizer, models, normalizers, pre_tokenizers, processors

from physrag.dense.embed import Embedder
from physrag.dense.models import EmbeddingModel, ModelFile, local_path
from physrag.registry.loader import parse_registry
from physrag.registry.models import Source
from physrag.registry.urls import comparable_url
from physrag.resolve.git import RemoteCache
from support.benchmark import registry_document, source_entry
from support.git_remote import LocalRemote

WORDS = (
    "query",
    "poisson",
    "bracket",
    "observables",
    "hilbert",
    "space",
    "inner",
    "product",
    "lorentz",
    "boost",
    "energy",
    "momentum",
    "def",
    "theorem",
    "structure",
)
DIMENSIONS = 32
PAD_STATE = 100.0


def tiny_tokenizer(words: Sequence[str] = WORDS) -> Tokenizer:
    vocabulary = {"[PAD]": 0, "[UNK]": 1, "[CLS]": 2}
    vocabulary.update({word: index for index, word in enumerate(words, start=3)})
    tokenizer = Tokenizer(models.WordLevel(vocabulary, unk_token="[UNK]"))  # noqa: S106
    tokenizer.normalizer = normalizers.Lowercase()
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.post_processor = processors.TemplateProcessing(
        single="[CLS] $A", special_tokens=[("[CLS]", 2)]
    )
    return tokenizer


class FakeSession:
    def __init__(
        self,
        dimensions: int = DIMENSIONS,
        inputs: Sequence[str] = ("input_ids", "attention_mask", "token_type_ids"),
        *,
        extra_dimension: bool = False,
    ) -> None:
        self.dimensions = dimensions
        self.inputs = tuple(inputs)
        self.extra_dimension = extra_dimension
        self.calls: list[dict[str, NDArray[np.int64]]] = []

    def get_inputs(self) -> list[SimpleNamespace]:
        return [SimpleNamespace(name=name) for name in self.inputs]

    def run(
        self, output_names: None, input_feed: dict[str, NDArray[np.int64]]
    ) -> list[NDArray[Any]]:
        assert output_names is None
        self.calls.append(input_feed)
        ids = input_feed["input_ids"]
        mask = input_feed["attention_mask"]
        width = self.dimensions + (1 if self.extra_dimension else 0)
        states = np.zeros((*ids.shape, width), dtype=np.float32)
        rows, columns = np.indices(ids.shape)
        states[rows, columns, ids % self.dimensions] = 1.0
        states[mask == 0] = PAD_STATE
        states[:, 0, :] = (states * mask[:, :, None]).sum(axis=1)
        return [states]


def tiny_model(
    pooling: Literal["cls", "mean"] = "mean",
    *,
    model_id: str = "tiny-test",
    onnx: ModelFile | None = None,
    tokenizer: ModelFile | None = None,
) -> EmbeddingModel:
    return EmbeddingModel(
        id=model_id,
        repository="example/tiny",
        revision="0" * 40,
        licence="Apache-2.0",
        onnx=onnx or ModelFile("onnx/model.onnx", 1, "0" * 64),
        tokenizer=tokenizer or ModelFile("tokenizer.json", 1, "0" * 64),
        dimensions=DIMENSIONS,
        pooling=pooling,
        max_tokens=512,
        pad_token="[PAD]",  # noqa: S106 - a vocabulary entry, not a password
        query_prefix="query ",
    )


def tiny_embedder(
    model: EmbeddingModel | None = None, *, max_tokens: int = 64, batch_size: int = 2
) -> Embedder:
    return Embedder(
        model or tiny_model(),
        tiny_tokenizer(),
        FakeSession(),
        max_tokens=max_tokens,
        batch_size=batch_size,
    )


GRAPH = b"not really an ONNX graph"


def write_model_files(models_dir: Path, model_id: str = "tiny-test") -> EmbeddingModel:
    """Write the tiny tokenizer and a stand-in graph where the prototype keeps model files,
    and return a model that pins them."""
    tokenizer = tiny_tokenizer().to_str().encode()
    pinned = tiny_model(
        model_id=model_id,
        onnx=ModelFile("onnx/model.onnx", len(GRAPH), hashlib.sha256(GRAPH).hexdigest()),
        tokenizer=ModelFile(
            "tokenizer.json", len(tokenizer), hashlib.sha256(tokenizer).hexdigest()
        ),
    )
    for file, data in ((pinned.onnx, GRAPH), (pinned.tokenizer, tokenizer)):
        path = local_path(models_dir, pinned, file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return pinned


EXAMPLE_URL = "https://github.com/example/Example.git"
SECOND_URL = "https://github.com/example/Second.git"
MECHANICS = """\
namespace Mechanics

/-- The Poisson bracket of two observables. -/
def poissonBracket (f g : Nat) : Nat := f + g

/-- The inner product on a Hilbert space. -/
def inner (x y : Nat) : Nat := x * y

/-- A Lorentz boost. -/
def boost (v : Nat) : Nat := v

end Mechanics
"""
TWINS = "theorem twinA : True := trivial\n\ntheorem twinB : True := trivial\n"


class DenseSources:
    """Two sources in local Git repositories: one with five declarations and a file that is
    not UTF-8, one with a Lean file that declares nothing."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.example = LocalRemote(root / "example")
        self.example.commit(
            {
                "Example.lean": "import Example.Mechanics\n",
                "Example/Mechanics.lean": MECHANICS,
                "Example/Twins.lean": TWINS,
                "Example/Latin1.lean": b"-- caf\xe9\n",
            }
        )
        self.second = LocalRemote(root / "second")
        self.second.commit({"Second/Notes.lean": "-- Nothing declared here.\n"})

    def cache(self, name: str = "snapshots") -> RemoteCache:
        url_map = {
            comparable_url(EXAMPLE_URL): self.example.url,
            comparable_url(SECOND_URL): self.second.url,
        }
        return RemoteCache(self.root / name, protocols=("file",), url_map=url_map, partial=False)

    @property
    def sources(self) -> tuple[Source, ...]:
        document = registry_document(
            source_entry("example", EXAMPLE_URL, "Example"),
            source_entry("second", SECOND_URL, "Second"),
        )
        return parse_registry(yaml.safe_dump(document)).sources
