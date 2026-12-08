"""Relevance scores for query and text pairs, from a pinned cross-encoder on ONNX Runtime's
CPU provider.

The model reads the query and a text together, as the pair its own ``tokenizer.json``
makes of them, and gives one logit: the higher, the more relevant the text. A pair longer
than the model's token limit loses tokens from the longer of the two first. Pairs run one
at a time, unpadded, which was the fastest way on a laptop's CPU.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Final

import numpy as np
from tokenizers import Tokenizer

from physrag.dense.embed import Session, cpu_session
from physrag.dense.models import ModelError, RerankerModel, local_path, read_verified

_INPUTS: Final = frozenset({"input_ids", "attention_mask", "token_type_ids"})


class Reranker:
    def __init__(self, model: RerankerModel, tokenizer: Tokenizer, session: Session) -> None:
        names = [str(node.name) for node in session.get_inputs()]
        unexpected = sorted(set(names) - _INPUTS)
        if unexpected or not {"input_ids", "attention_mask"} <= set(names):
            raise ModelError(f"{model.id}: unexpected model inputs {sorted(names)}")
        tokenizer.no_padding()
        tokenizer.enable_truncation(model.max_tokens, strategy="longest_first")
        self.model = model
        self._tokenizer = tokenizer
        self._session = session
        self._inputs = names

    def scores(self, query: str, texts: Sequence[str]) -> list[float]:
        """The relevance of each text to the query, in order."""
        return [self._score(query, text) for text in texts]

    def _score(self, query: str, text: str) -> float:
        encoding = self._tokenizer.encode(query, text)
        feeds = {
            "input_ids": np.array([encoding.ids], dtype=np.int64),
            "attention_mask": np.array([encoding.attention_mask], dtype=np.int64),
            "token_type_ids": np.array([encoding.type_ids], dtype=np.int64),
        }
        logits = self._session.run(None, {name: feeds[name] for name in self._inputs})[0]
        if logits.shape != (1, 1):
            raise ModelError(
                f"{self.model.id}: the model returned shape {logits.shape}; expected (1, 1)"
            )
        score = float(logits[0, 0])
        if not math.isfinite(score):
            raise ModelError(f"{self.model.id}: the model returned a score that is not finite")
        return score


def load(model: RerankerModel, models_dir: Path, *, threads: int | None = None) -> Reranker:
    """The model's reranker, from files checked against their pinned digests, as
    :func:`physrag.dense.embed.load` builds an embedder."""
    tokenizer_bytes = read_verified(local_path(models_dir, model, model.tokenizer), model.tokenizer)
    graph = read_verified(local_path(models_dir, model, model.onnx), model.onnx)
    tokenizer = Tokenizer.from_str(tokenizer_bytes.decode("utf-8"))
    session = cpu_session(graph, threads)
    del graph
    return Reranker(model, tokenizer, session)
