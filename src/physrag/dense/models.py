"""Models PhysRAG may load, pinned to files checked by SHA-256: embedding models, and the
reranker that ``--rerank`` uses. The descriptions that ``--combined`` reads are pinned here too.

A model is admitted only as files listed here: an ONNX graph and a ``tokenizer.json``,
each at a fixed revision of its repository, with its size and SHA-256. Nothing from the
model's repository runs: no Python, no pickle, no remote code. The files are fetched over
HTTPS, checked before they are kept, and checked again each time they are loaded.

This module uses only the standard library, so the CLI can list models without the
``dense`` extra.
"""

from __future__ import annotations

import contextlib
import hashlib
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.client import HTTPMessage
from pathlib import Path, PurePosixPath
from typing import IO, Final, Literal
from urllib.request import Request

HUB: Final = "https://huggingface.co"
LOOKUP_MODEL: Final = "bge-small-en-v1.5"
"""The model the lookup's index is kept current with: the maintainer's choice on
5 December 2026, on cost (ADR 0005, decision 2)."""
LARGE_MODEL: Final = "qwen3-embedding-0.6b"
"""The larger model of the ranked lookup's second search by meaning (experiments/close-gap)."""
DEFAULT_MAX_TOKENS: Final = 512
DEFAULT_BATCH: Final = 1
"""Texts per model call. On a laptop CPU, one at a time embedded Physlib 19% faster than
batches of 32, with identical vectors (docs/dense-prototype.md)."""
_CHUNK: Final = 1024 * 1024


class ModelError(Exception):
    """A model file is missing, the wrong size, or does not match its digest."""


@dataclass(frozen=True, slots=True)
class ModelFile:
    path: str
    """Path in the model's repository. Here it is kept under its file name alone."""
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class EmbeddingModel:
    id: str
    repository: str
    revision: str
    """Full commit of the repository on the hub."""
    licence: str
    """SPDX identifier, as the repository states it."""
    onnx: ModelFile
    tokenizer: ModelFile
    dimensions: int
    pooling: Literal["cls", "mean", "last"]
    max_tokens: int
    """The most tokens the model accepts."""
    pad_token: str
    query_prefix: str = ""
    document_prefix: str = ""

    @property
    def files(self) -> tuple[ModelFile, ModelFile]:
        return (self.onnx, self.tokenizer)

    def url(self, file: ModelFile) -> str:
        return f"{HUB}/{self.repository}/resolve/{self.revision}/{file.path}"

    def fingerprint(self) -> dict[str, object]:
        """What identifies the model in an index manifest."""
        return {
            "id": self.id,
            "repository": self.repository,
            "revision": self.revision,
            "licence": self.licence,
            "files": {file.path: f"sha256:{file.sha256}" for file in self.files},
            "dimensions": self.dimensions,
            "pooling": self.pooling,
            "query_prefix": self.query_prefix,
            "document_prefix": self.document_prefix,
        }


MODELS: Final[Mapping[str, EmbeddingModel]] = {
    model.id: model
    for model in (
        EmbeddingModel(
            id="bge-small-en-v1.5",
            repository="BAAI/bge-small-en-v1.5",
            revision="5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
            licence="MIT",
            onnx=ModelFile(
                "onnx/model.onnx",
                133_093_490,
                "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
            ),
            tokenizer=ModelFile(
                "tokenizer.json",
                711_396,
                "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
            ),
            dimensions=384,
            pooling="cls",
            max_tokens=512,
            pad_token="[PAD]",  # noqa: S106 - a vocabulary entry, not a password
            query_prefix="Represent this sentence for searching relevant passages: ",
        ),
        EmbeddingModel(
            id="jina-embeddings-v2-base-code",
            repository="jinaai/jina-embeddings-v2-base-code",
            revision="516f4baf13dec4ddddda8631e019b5737c8bc250",
            licence="Apache-2.0",
            onnx=ModelFile(
                "onnx/model.onnx",
                641_517_466,
                "63363fc178428b74620c6f3780cbc7191883fa5c7f84c0945c45eb5c4256733b",
            ),
            tokenizer=ModelFile(
                "tokenizer.json",
                2_561_316,
                "b01c78a902aa4facb2f47f95449f48e2f7bbfea5d2472ee2f6ce92323c6f86e5",
            ),
            dimensions=768,
            pooling="mean",
            max_tokens=8192,
            pad_token="<pad>",  # noqa: S106 - a vocabulary entry, not a password
        ),
        EmbeddingModel(
            id=LARGE_MODEL,
            # The ONNX export of Qwen/Qwen3-Embedding-0.6B (Apache-2.0); its repository states
            # no licence of its own.
            repository="onnx-community/Qwen3-Embedding-0.6B-ONNX",
            revision="c25a394dd583836952667c12f008335071b3f43d",
            licence="Apache-2.0",
            onnx=ModelFile(
                "onnx/model_int8.onnx",
                613_527_539,
                "6d0ea863f78b4a84afa3c7fcba1ec341572b5e28121aef77b7092b1dfdf679c7",
            ),
            tokenizer=ModelFile(
                "tokenizer.json",
                11_423_705,
                "def76fb086971c7867b829c23a26261e38d9d74e02139253b38aeb9df8b4b50a",
            ),
            dimensions=1024,
            pooling="last",
            max_tokens=512,
            pad_token="<|endoftext|>",  # noqa: S106 - a vocabulary entry, not a password
            query_prefix=(
                "Instruct: Given a Mathlib search query, retrieve the Lean declaration it asks "
                "for\nQuery: "
            ),
        ),
    )
}


@dataclass(frozen=True, slots=True)
class RerankerModel:
    """A cross-encoder: it reads a query and a text together and gives one score, higher
    for a better match."""

    id: str
    repository: str
    revision: str
    """Full commit of the repository on the hub."""
    licence: str
    """SPDX identifier, as the repository states it."""
    onnx: ModelFile
    tokenizer: ModelFile
    max_tokens: int
    """The most tokens of a query and a text together that are scored; the rest of the
    text is cut."""

    @property
    def files(self) -> tuple[ModelFile, ModelFile]:
        return (self.onnx, self.tokenizer)

    def url(self, file: ModelFile) -> str:
        return f"{HUB}/{self.repository}/resolve/{self.revision}/{file.path}"


RERANK_MODEL: Final = "gte-reranker-modernbert-base"
"""The reranker of ``--rerank``: the best of three measured on 8 December 2026
(docs/lookup.md, "Re-ranking")."""

RERANKERS: Final[Mapping[str, RerankerModel]] = {
    model.id: model
    for model in (
        RerankerModel(
            id=RERANK_MODEL,
            repository="Alibaba-NLP/gte-reranker-modernbert-base",
            revision="f7481e6055501a30fb19d090657df9ec1f79ab2c",
            licence="Apache-2.0",
            onnx=ModelFile(
                "onnx/model.onnx",
                598_803_940,
                "c6d3226502addbcd4d2cf273802957ebf8a2a6bf94037dcb9b1d95bfc01e5d93",
            ),
            tokenizer=ModelFile(
                "tokenizer.json",
                3_583_499,
                "2aea6ff4701d063e7e029b6be695a1659f2caaa2ae4fb0e8b18285818271becd",
            ),
            max_tokens=512,
        ),
    )
}


@dataclass(frozen=True, slots=True)
class DescriptionSet:
    """A published file of plain-English descriptions: data, not a model, fetched and checked
    the same way."""

    id: str
    repository: str
    revision: str
    licence: str
    data: ModelFile

    @property
    def files(self) -> tuple[ModelFile]:
        return (self.data,)

    def url(self, file: ModelFile) -> str:
        return f"{HUB}/datasets/{self.repository}/resolve/{self.revision}/{file.path}"


DESCRIPTIONS: Final = DescriptionSet(
    id="mathlib-descriptions",
    repository="FrenzyMath/lsv2-mathlib-v4.28.0-rc1-jsonl",
    revision="c5f07cc71d42fa6a54ed16e2e5d3eb6b657367a0",
    licence="Apache-2.0",
    data=ModelFile(
        "lsv2-mathlib-v4.28.0-rc1.jsonl",
        332_091_886,
        "457ab5db0288307d8910215d73c3917149164edb4e3e4bdc1e5daab6f895f634",
    ),
)


@dataclass(frozen=True, slots=True)
class TreeSet:
    """The ranked lookup's trees (ADR 0007): LightGBM text, numbers only, published as a
    release of this repository and fetched and checked like a model."""

    id: str
    repository: str
    tag: str
    licence: str
    choose: ModelFile
    order: ModelFile
    about: ModelFile

    @property
    def revision(self) -> str:
        """The release tag, which names the trees as a commit names a model."""
        return self.tag

    @property
    def files(self) -> tuple[ModelFile, ModelFile, ModelFile]:
        return (self.choose, self.order, self.about)

    def url(self, file: ModelFile) -> str:
        return f"https://github.com/{self.repository}/releases/download/{self.tag}/{file.path}"


TREES: Final = TreeSet(
    id="ranked-trees",
    repository="Sudo-RR/PhysRAG",
    tag="trees-20261230",
    licence="Apache-2.0",
    choose=ModelFile(
        "choose.txt", 365_147, "a4ca904569686894618b847d9283228de08eec8d6c1dca6125f06a51bf22e8c5"
    ),
    order=ModelFile(
        "order.txt", 359_978, "8c0d6b8e15b2e360060a426e269b0fc38e27775d96cd7367e587f50a2930d4dc"
    ),
    about=ModelFile(
        "ranker.json", 38, "c05bc0933851b76a3e4474f95eb6cb95f2e9b49a909769d70df69123aa4109cf"
    ),
)

type PinnedModel = EmbeddingModel | RerankerModel | DescriptionSet | TreeSet


def pinned() -> dict[str, PinnedModel]:
    """Everything ``physrag dense fetch`` can fetch, by ID: embedding models, rerankers, the
    descriptions and the ranked lookup's trees."""
    return {**MODELS, **RERANKERS, DESCRIPTIONS.id: DESCRIPTIONS, TREES.id: TREES}


def local_path(models_dir: Path, model: PinnedModel, file: ModelFile) -> Path:
    """Where the file is kept: ``<models_dir>/<model id>/<file name>``. The layout is flat
    and names no revision, to stay short on Windows; the digest says which file it is."""
    return models_dir / model.id / PurePosixPath(file.path).name


def read_verified(path: Path, file: ModelFile) -> bytes:
    """The file's bytes, once they match its size and digest. Loading from these bytes,
    not from the path again, means what was checked is what is used."""
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        raise ModelError(f"{path.as_posix()} is missing; fetch the model first") from None
    if size != file.size:
        raise ModelError(f"{path.as_posix()}: {size} bytes; expected {file.size}")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != file.sha256:
        raise ModelError(f"{path.as_posix()} does not match its pinned SHA-256")
    return data


def _matches(path: Path, file: ModelFile) -> bool:
    if not path.is_file() or path.stat().st_size != file.size:
        return False
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest() == file.sha256


class _HttpsOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to another HTTPS URL. The hub sends downloads to a CDN."""

    def redirect_request(
        self,
        req: Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: HTTPMessage,
        newurl: str,
    ) -> Request | None:
        if not newurl.startswith("https://"):
            raise ModelError(f"refused a redirect to a URL that is not HTTPS: {newurl[:200]!r}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


type Opener = Callable[[str], contextlib.AbstractContextManager[IO[bytes]]]


def open_https(url: str) -> contextlib.AbstractContextManager[IO[bytes]]:
    """Open an HTTPS URL, following redirects only to HTTPS."""
    if not url.startswith("https://"):
        raise ModelError(f"refused a URL that is not HTTPS: {url[:200]!r}")
    opener = urllib.request.build_opener(_HttpsOnlyRedirect)
    response: IO[bytes] = opener.open(url, timeout=60)
    return contextlib.closing(response)


def fetch(
    model: PinnedModel,
    models_dir: Path,
    *,
    opener: Opener = open_https,
    progress: Callable[[ModelFile, str], None] | None = None,
) -> Path:
    """Download any of the model's files that are missing or do not match, and return the
    model's directory. Each file is streamed to a temporary file, refused as soon as it
    grows past its pinned size, checked, and only then moved into place. ``progress`` is
    told ``"present"`` or ``"fetched"`` for each file."""
    for file in model.files:
        target = local_path(models_dir, model, file)
        if _matches(target, file):
            if progress:
                progress(file, "present")
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".partial")
        digest = hashlib.sha256()
        received = 0
        try:
            with opener(model.url(file)) as response, partial.open("wb") as handle:
                while chunk := response.read(_CHUNK):
                    received += len(chunk)
                    if received > file.size:
                        raise ModelError(f"{model.url(file)}: more than {file.size} bytes")
                    digest.update(chunk)
                    handle.write(chunk)
            if received != file.size:
                raise ModelError(f"{model.url(file)}: {received} bytes; expected {file.size}")
            if digest.hexdigest() != file.sha256:
                raise ModelError(f"{model.url(file)} does not match its pinned SHA-256")
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        if progress:
            progress(file, "fetched")
    return models_dir / model.id
