"""Read from Git remotes without running anything they contain (SPECIFICATION §4.2, §9.1).

Against an upstream repository PhysRAG only ever runs Git's own transport: no checkout,
hooks, submodules, filters, LFS or Lake. Each remote gets a bare partial clone in the
cache, and files are read straight from Git objects.

Every Git call refuses redirects, stored credentials, prompts and every transport but
https. It also ignores the user's global Git configuration, whose ``insteadOf`` rules
could send a fetch to another host. The system configuration is kept, because on some
platforms it holds the TLS settings.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from physrag.registry.urls import comparable_url

GIT_TIMEOUT_SECONDS: Final = 900
COMMIT_SHA: Final = re.compile(r"^[0-9a-f]{40}$")
_REGULAR_FILE_MODES: Final = frozenset({"100644", "100755"})
_STDERR_LIMIT: Final = 600
_LOCAL_PREFIX: Final = "refs/physrag/"
_HISTORY_KEY: Final = "physrag.history"
# Git refuses a --git-dir longer than PATH_MAX - 40 characters, which is 220 on Windows.
GIT_DIR_MAX_CHARS: Final = 220 if os.name == "nt" else 4056


class GitError(Exception):
    """A Git command failed. The message ends with Git's own error, minus control characters."""


class FileTooLarge(GitError):
    """A file in the repository is larger than the caller allows."""


class NotARegularFile(GitError):
    """The path names a directory, symbolic link or submodule, which PhysRAG never follows."""


def _printable(text: str) -> str:
    cleaned = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(cleaned.split())[:_STDERR_LIMIT]


@dataclass(frozen=True, slots=True)
class GitRunner:
    """Runs Git with the fixed, hardened configuration described in the module docstring."""

    global_config: Path
    protocols: tuple[str, ...] = ("https",)
    executable: str | None = None
    timeout_seconds: float = GIT_TIMEOUT_SECONDS

    def config_args(self) -> list[str]:
        args = ["-c", "protocol.allow=never"]
        for protocol in self.protocols:
            args += ["-c", f"protocol.{protocol}.allow=always"]
        for setting in (
            "http.followRedirects=false",
            "credential.helper=",
            "core.askPass=",
            "transfer.fsckObjects=true",
            "fetch.recurseSubmodules=false",
            "gc.auto=0",
            "maintenance.auto=false",
            "core.longPaths=true",  # Git for Windows: cache paths can pass 260 characters
        ):
            args += ["-c", setting]
        return args

    def environment(self) -> dict[str, str]:
        env = {
            key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")
        }
        env.update(
            GIT_CONFIG_GLOBAL=str(self.global_config),
            GIT_TERMINAL_PROMPT="0",
            GCM_INTERACTIVE="never",
            GIT_LFS_SKIP_SMUDGE="1",
            LC_ALL="C",
        )
        return env

    def run(
        self,
        args: Sequence[str],
        *,
        git_dir: Path | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> bytes:
        executable = self.executable or shutil.which("git")
        if executable is None:
            raise GitError("git is not installed or not on PATH")
        argv = [executable, *self.config_args()]
        if git_dir is not None:
            argv.append(f"--git-dir={git_dir}")
        argv += args
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell; see module docstring
                argv,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                env={**self.environment(), **(extra_env or {})},
                timeout=self.timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise GitError(f"git {args[0]} timed out after {self.timeout_seconds:g} s") from None
        except OSError as error:
            raise GitError(f"git could not be started: {error.strerror or error}") from None
        if completed.returncode != 0:
            detail = _printable(completed.stderr.decode("utf-8", "replace")) or "no error output"
            raise GitError(f"git {args[0]} failed: {detail}")
        return completed.stdout


@dataclass(frozen=True, slots=True)
class TagObject:
    """The parsed header of an annotated tag. Its message is upstream data, never instructions."""

    object_id: str
    target: str
    target_type: str
    name: str
    tagger_email: str | None


@dataclass(slots=True)
class CachedRepository:
    """A bare partial clone of one remote. Shallow (one commit) unless history is requested."""

    path: Path
    fetch_url: str
    runner: GitRunner

    def git(self, *args: str, lazy_fetch: bool = True) -> bytes:
        """Run Git here. Reading a missing object fetches it, unless ``lazy_fetch`` is off."""
        extra = None if lazy_fetch else {"GIT_NO_LAZY_FETCH": "1"}
        return self.runner.run(args, git_dir=self.path, extra_env=extra)

    def _text(self, *args: str) -> str:
        return self.git(*args).decode("utf-8", "replace").strip()

    def ensure(self) -> None:
        if not (self.path / "HEAD").is_file():
            self.path.mkdir(parents=True, exist_ok=True)
            self.runner.run(["init", "--bare", "--quiet", "--template=", str(self.path)])
            self.git("config", "remote.origin.promisor", "true")
            self.git("config", "remote.origin.partialclonefilter", "blob:none")
        self.git("config", "remote.origin.url", self.fetch_url)

    def has_history(self) -> bool:
        try:
            return self._text("config", "--get", _HISTORY_KEY) == "true"
        except GitError:
            return False

    def fetch(self, refspecs: Sequence[str], *, history: bool = False) -> None:
        """Fetch refspecs. With history, keep every commit (no trees or blobs until read)."""
        args = ["fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head"]
        if history or self.has_history():
            args.append("--filter=tree:0")
            if (self.path / "shallow").exists():
                args.append("--unshallow")
            if history:
                self.git("config", _HISTORY_KEY, "true")
        else:
            args += ["--filter=blob:none", "--depth=1"]
        self.git(*args, "origin", *refspecs)

    def resolve_ref(self, ref: str, *, history: bool = False) -> str:
        """Fetch a branch, tag or full SHA and return the commit it names."""
        if COMMIT_SHA.fullmatch(ref):
            self.fetch_commit(ref, history=history)
            return ref
        local = _LOCAL_PREFIX + ref.removeprefix("refs/")
        self.fetch([f"+{ref}:{local}"], history=history)
        return self.peel(local)

    def fetch_commit(self, sha: str, *, history: bool = False) -> None:
        if not COMMIT_SHA.fullmatch(sha):
            raise GitError(f"{sha!r} is not a full commit SHA")
        if not self.contains(sha):
            self.fetch([f"+{sha}:{_LOCAL_PREFIX}pins/{sha}"], history=history)

    def contains(self, sha: str) -> bool:
        try:
            self.git("cat-file", "-e", f"{sha}^{{commit}}", lazy_fetch=False)
        except GitError:
            return False
        return True

    def list_remote(self, patterns: Iterable[str]) -> dict[str, str]:
        """Remote refs matching the patterns, including peeled ``^{}`` entries for tags."""
        output = self._text("ls-remote", "origin", *patterns)
        return {
            name: sha for sha, _, name in (line.partition("\t") for line in output.splitlines())
        }

    def rev_parse(self, name: str) -> str:
        return self._text("rev-parse", "--verify", "--quiet", "--end-of-options", name)

    def peel(self, name: str) -> str:
        return self.rev_parse(f"{name}^{{commit}}")

    def tree(self, commit: str) -> str:
        return self.rev_parse(f"{commit}^{{tree}}")

    def object_type(self, name: str) -> str:
        return self._text("cat-file", "-t", name)

    def read_tag(self, object_id: str) -> TagObject:
        header, _, _message = self.git("cat-file", "tag", object_id).partition(b"\n\n")
        fields: dict[str, str] = {}
        for line in header.decode("utf-8", "replace").splitlines():
            key, _, value = line.partition(" ")
            fields.setdefault(key, value)
        email = re.search(r"<([^<>]*)>", fields.get("tagger", ""))
        return TagObject(
            object_id=object_id,
            target=fields.get("object", ""),
            target_type=fields.get("type", ""),
            name=fields.get("tag", ""),
            tagger_email=email.group(1) if email else None,
        )

    def first_parent_history(self, commit: str) -> list[str]:
        """Commits on ``commit``'s first-parent chain, newest first."""
        return self._text("rev-list", "--first-parent", commit).split()

    def read_file(self, commit: str, path: str, *, max_bytes: int) -> bytes | None:
        """The file's bytes at ``commit``, or None if it is absent. Never follows links."""
        listing = self.git("ls-tree", "-z", "--full-tree", commit, "--", path)
        if not listing:
            return None
        meta, _, _name = listing.rstrip(b"\0").decode("utf-8", "replace").partition("\t")
        mode, kind, object_id = meta.split()
        if kind != "blob" or mode not in _REGULAR_FILE_MODES:
            raise NotARegularFile(f"is not a regular file (mode {mode}); links are never followed")
        size = int(self._text("cat-file", "-s", object_id))
        if size > max_bytes:
            raise FileTooLarge(f"is {size} bytes; the limit is {max_bytes}")
        return self.git("cat-file", "blob", object_id)


@dataclass(slots=True)
class RemoteCache:
    """One cached repository per remote, keyed by host and path, so a shared dependency is
    fetched once. ``url_map`` exists for tests: it points a registry URL at a local repository."""

    root: Path
    protocols: tuple[str, ...] = ("https",)
    url_map: Mapping[str, str] = field(default_factory=dict)
    executable: str | None = None
    runner: GitRunner = field(init=False)
    _repositories: dict[str, CachedRepository] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        # Absolute, because Git resolves GIT_CONFIG_GLOBAL from its own working directory,
        # and ``git init`` changes into the new repository first.
        self.root = self.root.absolute()
        self.root.mkdir(parents=True, exist_ok=True)
        empty_config = self.root / "empty.gitconfig"
        if not empty_config.exists():
            empty_config.write_bytes(b"")
        self.runner = GitRunner(
            global_config=empty_config, protocols=self.protocols, executable=self.executable
        )

    def repository(self, url: str) -> CachedRepository:
        key = comparable_url(url)
        if key not in self._repositories:
            slug = re.sub(r"[^a-z0-9]+", "-", key.rsplit("/", 1)[-1])[:40] or "repo"
            digest = hashlib.sha256(key.encode()).hexdigest()[:16]
            path = self.root / "repos" / f"{slug}-{digest}.git"
            if len(str(path)) > GIT_DIR_MAX_CHARS:
                raise GitError(
                    f"the cache path {path} is {len(str(path))} characters and Git accepts at "
                    f"most {GIT_DIR_MAX_CHARS} here; choose a shorter cache directory"
                )
            repository = CachedRepository(
                path=path,
                fetch_url=self.url_map.get(key, url),
                runner=self.runner,
            )
            repository.ensure()
            self._repositories[key] = repository
        return self._repositories[key]
