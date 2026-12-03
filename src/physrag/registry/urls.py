"""Repository identity shared by the registry, the resolver and policy modules."""

from __future__ import annotations

from urllib.parse import urlsplit


def comparable_url(url: str) -> str:
    """Host and path, lower-case, without a trailing slash or .git: one key per repository."""
    parts = urlsplit(url)
    path = parts.path.rstrip("/").removesuffix(".git").lower()
    return f"{parts.hostname}{path}"
