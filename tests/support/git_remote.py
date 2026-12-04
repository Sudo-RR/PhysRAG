"""Local Git repositories that stand in for upstream remotes in tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

AUTHOR = "Test Author"
AUTHOR_EMAIL = "author@example.test"


def git(
    *args: str,
    cwd: Path,
    global_config: Path,
    env: Mapping[str, str] | None = None,
    stdin: bytes = b"",
) -> str:
    executable = shutil.which("git")
    assert executable is not None, "the tests need git"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=str(global_config),
        GIT_AUTHOR_NAME=AUTHOR,
        GIT_AUTHOR_EMAIL=AUTHOR_EMAIL,
        GIT_COMMITTER_NAME=AUTHOR,
        GIT_COMMITTER_EMAIL=AUTHOR_EMAIL,
    )
    environment.update(env or {})
    completed = subprocess.run(  # noqa: S603 - test helper, fixed argv
        [executable, "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        cwd=cwd,
        env=environment,
        input=stdin,
        capture_output=True,
        check=True,
    )
    return completed.stdout.decode().strip()


class LocalRemote:
    """A working repository whose ``main`` branch plays an upstream remote."""

    def __init__(self, path: Path) -> None:
        self.path = path
        path.mkdir(parents=True)
        self.global_config = path.parent / f"{path.name}.gitconfig"
        self.global_config.write_bytes(b"")
        self.git("init", "--quiet", "--initial-branch=main")
        self.git("config", "uploadpack.allowFilter", "true")
        self.git("config", "uploadpack.allowAnySHA1InWant", "true")
        self.git("config", "core.autocrlf", "false")

    @property
    def url(self) -> str:
        return self.path.as_uri()

    def git(self, *args: str, env: Mapping[str, str] | None = None, stdin: bytes = b"") -> str:
        return git(*args, cwd=self.path, global_config=self.global_config, env=env, stdin=stdin)

    def commit(
        self,
        files: Mapping[str, str | bytes | None] | None = None,
        message: str = "change",
        *,
        date: str | None = None,
        author: str | None = None,
    ) -> str:
        """Write (or, for None, delete) files, commit everything, and return the commit.
        ``date`` (ISO 8601) sets both author and committer dates; ``author`` the author's name."""
        for name, content in (files or {}).items():
            target = self.path / name
            if content is None:
                target.unlink(missing_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content.encode() if isinstance(content, str) else content)
        env: dict[str, str] = {}
        if date is not None:
            env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        if author is not None:
            env["GIT_AUTHOR_NAME"] = author
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "-m", message, env=env)
        return self.head()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def tag(
        self, name: str, target: str, *, tagger_email: str = AUTHOR_EMAIL, annotated: bool = True
    ) -> str:
        if annotated:
            self.git(
                "tag",
                "--force",
                "-a",
                "-m",
                f"{name} message",
                name,
                target,
                env={"GIT_COMMITTER_EMAIL": tagger_email},
            )
        else:
            self.git("tag", "--force", name, target)
        return self.git("rev-parse", f"refs/tags/{name}")

    def symlink(self, name: str, target: str) -> str:
        """Commit a symbolic link without touching the file system (works on Windows too)."""
        blob = self.git("hash-object", "-w", "--stdin", stdin=target.encode())
        self.git("update-index", "--add", "--cacheinfo", f"120000,{blob},{name}")
        self.git("commit", "--quiet", "-m", f"link {name}")
        return self.head()


def lake_project(
    library: str = "Example",
    *,
    toolchain: str = "leanprover/lean4:v4.36.0",
    packages: list[dict[str, object]] | None = None,
    requires: bool | None = None,
) -> dict[str, str]:
    """Files of a minimal standard Lake project."""
    packages = packages or []
    lakefile = f'name = "{library}"\n\n[[lean_lib]]\nname = "{library}"\n'
    if requires if requires is not None else bool(packages):
        lakefile += (
            '\n[[require]]\nname = "dep"\ngit = "https://github.com/example/Dep"\nrev = "main"\n'
        )
    files = {
        "lean-toolchain": toolchain + "\n",
        "lakefile.toml": lakefile,
        f"{library}.lean": "-- root module\n",
    }
    if packages:
        files["lake-manifest.json"] = manifest(packages)
    return files


def manifest(packages: list[dict[str, object]], version: str = "1.3.0") -> str:
    return json.dumps({"version": version, "packagesDir": ".lake/packages", "packages": packages})


def locked(name: str, url: str, rev: str, **extra: object) -> dict[str, object]:
    """One lake-manifest.json package entry."""
    entry: dict[str, object] = {
        "url": url,
        "type": "git",
        "subDir": None,
        "scope": "",
        "rev": rev,
        "name": name,
        "manifestFile": "lake-manifest.json",
        "inputRev": "main",
        "inherited": False,
        "configFile": "lakefile.toml",
    }
    entry.update(extra)
    return entry
