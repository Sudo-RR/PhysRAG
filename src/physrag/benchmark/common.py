"""Helpers shared by the benchmark modules: canonical digests, display-safe text and the
JSON schemas shipped with the package."""

from __future__ import annotations

import hashlib
import json
from functools import cache
from importlib.resources import files
from typing import Any, Final, cast

from jsonschema import Draft202012Validator

from physrag.registry.models import Source

SUBJECT_LIMIT: Final = 200


def canonical_json(document: object) -> bytes:
    """One byte string per value: sorted keys, no spaces, UTF-8."""
    return json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def text_digest(text: str) -> str:
    """Digest of a text file's content, independent of how a checkout ended its lines."""
    return digest(text.replace("\r\n", "\n").encode())


def clean(text: str, limit: int = SUBJECT_LIMIT) -> str:
    """Upstream text made safe to store and show: every character that is not printable,
    such as an escape sequence, a line break or a bidirectional control, becomes a space;
    runs of spaces collapse; at most ``limit`` characters remain."""
    printable = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(printable.split())[:limit]


def load_schema(name: str) -> dict[str, Any]:
    text = files("physrag.benchmark").joinpath(name).read_text(encoding="utf-8")
    return cast("dict[str, Any]", json.loads(text))


@cache
def validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(load_schema(name))


def root_module(source: Source, path: str) -> str | None:
    """The registered root whose Lean files include ``path``, if any. Root ``A.B`` covers
    ``A/B.lean`` and everything under ``A/B/``, inside the source's subdirectory."""
    prefix = f"{source.subdirectory}/" if source.subdirectory else ""
    if not path.startswith(prefix) or not path.endswith(".lean"):
        return None
    relative = path[len(prefix) :]
    for root in source.roots:
        directory = root.module.replace(".", "/")
        if relative == f"{directory}.lean" or relative.startswith(f"{directory}/"):
            return root.module
    return None
