"""Text to unit vectors, with a pinned model on ONNX Runtime's CPU provider.

Texts are tokenized by the model's own ``tokenizer.json``, truncated to ``max_tokens``,
and run in batches of similar length so little is spent on padding. The first output,
the last hidden state, is pooled (the first token's state, the mean over real tokens, or the
last real token's state) and scaled to unit length, so a dot product is the cosine similarity.
A model exported for generation, which also takes positions and a cache of earlier tokens, is
given the positions and an empty cache.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Final, Protocol

import numpy as np
from numpy.typing import NDArray
from tokenizers import Tokenizer

from physrag.dense.models import (
    DEFAULT_BATCH,
    EmbeddingModel,
    ModelError,
    local_path,
    read_verified,
)

_INPUTS: Final = frozenset({"input_ids", "attention_mask", "token_type_ids", "position_ids"})
_CACHE: Final = "past_key_values."
_HIDDEN: Final = "last_hidden_state"

type Vectors = NDArray[np.float32]


class Session(Protocol):
    """The part of ``onnxruntime.InferenceSession`` the embedder uses."""

    def get_inputs(self) -> Sequence[Any]: ...

    def get_outputs(self) -> Sequence[Any]: ...

    def run(
        self, output_names: list[str] | None, input_feed: dict[str, NDArray[Any]]
    ) -> Sequence[NDArray[Any]]: ...


class Embedder:
    def __init__(
        self,
        model: EmbeddingModel,
        tokenizer: Tokenizer,
        session: Session,
        *,
        max_tokens: int,
        batch_size: int = DEFAULT_BATCH,
    ) -> None:
        if not 1 <= max_tokens <= model.max_tokens:
            raise ModelError(f"max_tokens must be between 1 and {model.max_tokens}")
        if batch_size < 1:
            raise ModelError("batch_size must be at least 1")
        pad_id = tokenizer.token_to_id(model.pad_token)
        if pad_id is None:
            raise ModelError(f"{model.id}: the tokenizer has no {model.pad_token!r} token")
        nodes = list(session.get_inputs())
        names = [str(node.name) for node in nodes if not str(node.name).startswith(_CACHE)]
        unexpected = sorted(set(names) - _INPUTS)
        if unexpected or not {"input_ids", "attention_mask"} <= set(names):
            raise ModelError(f"{model.id}: unexpected model inputs {sorted(names)}")
        cache: dict[str, tuple[int, int]] = {}
        for node in nodes:
            if str(node.name).startswith(_CACHE):
                shape = list(node.shape)
                if len(shape) != 4 or not all(isinstance(n, int) for n in (shape[1], shape[3])):
                    raise ModelError(f"{model.id}: cannot feed an empty {node.name}")
                cache[str(node.name)] = (int(shape[1]), int(shape[3]))
        outputs = [str(node.name) for node in session.get_outputs()]
        # A generation export also returns its cache, which can be far larger than the states.
        self._outputs = [_HIDDEN] if cache and _HIDDEN in outputs else None
        self._cache = cache
        tokenizer.enable_truncation(max_tokens)
        tokenizer.enable_padding(pad_id=pad_id, pad_token=model.pad_token)
        self.model = model
        self.max_tokens = max_tokens
        self.batch_size = batch_size
        self._tokenizer = tokenizer
        self._session = session
        self._inputs = names

    def embed(
        self,
        texts: Sequence[str],
        *,
        query: bool = False,
        out: Vectors | None = None,
        progress: Callable[[int], None] | None = None,
    ) -> Vectors:
        """One unit vector per text, in order, written into ``out`` if given. Queries get
        the model's query prefix and documents its document prefix. ``progress`` is told
        how many texts each finished batch held."""
        prefix = self.model.query_prefix if query else self.model.document_prefix
        shape = (len(texts), self.model.dimensions)
        if out is None:
            out = np.empty(shape, dtype=np.float32)
        elif out.shape != shape or out.dtype != np.float32:
            raise ModelError(f"out must be float32 with shape {shape}")
        order = sorted(range(len(texts)), key=lambda index: (len(texts[index]), index))
        for start in range(0, len(order), self.batch_size):
            batch = order[start : start + self.batch_size]
            out[batch] = self._embed_batch([prefix + texts[index] for index in batch])
            if progress:
                progress(len(batch))
        return out

    def _embed_batch(self, texts: list[str]) -> Vectors:
        encodings = self._tokenizer.encode_batch(texts)
        ids = np.array([encoding.ids for encoding in encodings], dtype=np.int64)
        mask = np.array([encoding.attention_mask for encoding in encodings], dtype=np.int64)
        feeds: dict[str, NDArray[Any]] = {
            "input_ids": ids,
            "attention_mask": mask,
            "token_type_ids": np.array([encoding.type_ids for encoding in encodings], np.int64),
            # Padding is on the right, so each text's real tokens sit at 0, 1, 2, ...
            "position_ids": np.broadcast_to(np.arange(ids.shape[1], dtype=np.int64), ids.shape),
        }
        feed = {name: feeds[name] for name in self._inputs}
        for name, (heads, size) in self._cache.items():
            feed[name] = np.zeros((len(ids), heads, 0, size), dtype=np.float32)
        hidden = self._session.run(self._outputs, feed)[0]
        if hidden.shape != (*ids.shape, self.model.dimensions):
            raise ModelError(
                f"{self.model.id}: the model returned shape {hidden.shape}; expected "
                f"{(*ids.shape, self.model.dimensions)}"
            )
        states = hidden.astype(np.float32, copy=False)
        pooled: NDArray[Any]
        if self.model.pooling == "cls":
            pooled = states[:, 0, :]
        elif self.model.pooling == "last":
            last = np.maximum(mask.sum(axis=1) - 1, 0)
            pooled = states[np.arange(len(ids)), last, :]
        else:
            weights = mask[:, :, None].astype(np.float32)
            pooled = (states * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1.0)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        result: Vectors = (pooled / np.maximum(norms, 1e-12)).astype(np.float32)
        return result


def _onnxruntime() -> Any:
    """ONNX Runtime ships no type information, so it is imported untyped."""
    return importlib.import_module("onnxruntime")


def cpu_session(graph: bytes, threads: int | None) -> Session:
    """An ONNX Runtime session on the CPU provider, built from the graph's bytes, with every
    graph optimisation and ``threads`` threads (default: all)."""
    runtime = _onnxruntime()
    options = runtime.SessionOptions()
    options.graph_optimization_level = runtime.GraphOptimizationLevel.ORT_ENABLE_ALL
    if threads is not None:
        options.intra_op_num_threads = threads
    session: Session = runtime.InferenceSession(
        graph, sess_options=options, providers=["CPUExecutionProvider"]
    )
    return session


def load(
    model: EmbeddingModel,
    models_dir: Path,
    *,
    max_tokens: int,
    batch_size: int = DEFAULT_BATCH,
    threads: int | None = None,
) -> Embedder:
    """The model's embedder, from files checked against their pinned digests. Both are
    built from the checked bytes, so a file changed after the check is never used, and a
    graph cannot pull in external data files from disk."""
    tokenizer_bytes = read_verified(local_path(models_dir, model, model.tokenizer), model.tokenizer)
    graph = read_verified(local_path(models_dir, model, model.onnx), model.onnx)
    tokenizer = Tokenizer.from_str(tokenizer_bytes.decode("utf-8"))
    session = cpu_session(graph, threads)
    del graph
    return Embedder(model, tokenizer, session, max_tokens=max_tokens, batch_size=batch_size)
