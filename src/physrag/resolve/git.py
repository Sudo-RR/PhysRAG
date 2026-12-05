"""Read from Git remotes without running anything they contain (SPECIFICATION §4.2, §9.1).

Against an upstream repository PhysRAG only ever runs Git's own transport: no checkout,
hooks, submodules, filters, LFS or Lake. Each remote gets a bare partial clone in the
cache, and files are read straight from Git objects. A cache can instead hold full single
commits, for reading every file of a commit without one fetch per file.

Every Git call refuses redirects, stored credentials, prompts and every transport but
https. It also ignores the user's global Git configuration, whose ``insteadOf`` rules
could send a fetch to another host. The system configuration is kept, because on some
platforms it holds the TLS settings.
"""

from __future__ import annotations

import contextlib
import datetime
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


_COMMITTER = re.compile(r"(?P<name>.*) <[^<>]*> (?P<seconds>[0-9]+) [+-][0-9]{4}")
_OBJECT_ID = re.compile(r"[0-9a-f]{40}")
_REVERTS = re.compile(r"This reverts commit ([0-9a-f]{40})")


def _printable(text: str) -> str:
    cleaned = "".join(char if char.isprintable() else " " for char in text)
    return " ".join(cleaned.split())[:_STDERR_LIMIT]


def _local_ref(ref: str) -> str:
    """Where a fetch of ``ref`` (a ref or a full SHA) is kept in the cache."""
    if COMMIT_SHA.fullmatch(ref):
        return f"{_LOCAL_PREFIX}pins/{ref}"
    return _LOCAL_PREFIX + ref.removeprefix("refs/")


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
        stdin: bytes | None = None,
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
                input=stdin if stdin is not None else b"",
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


@dataclass(frozen=True, slots=True)
class TreeFile:
    """One entry of a commit's tree. ``size`` is None for entries that are not files."""

    path: str
    mode: str
    kind: str
    object_id: str
    size: int | None


@dataclass(frozen=True, slots=True)
class CommitInfo:
    """The parsed header of a commit. Author and subject are upstream text: data, never
    instructions, and not yet cleaned for display."""

    id: str
    parents: tuple[str, ...]
    author: str
    committed: datetime.datetime
    subject: str
    reverts: tuple[str, ...] = ()


def parse_commit(object_id: str, data: bytes) -> CommitInfo:
    """Parse a raw commit object, as ``git cat-file commit`` prints it. ``reverts`` lists
    the commits that ``git revert``'s message line "This reverts commit X." names."""
    header, _, message = data.partition(b"\n\n")
    parents: list[str] = []
    author = ""
    committed: datetime.datetime | None = None
    for line in header.decode("utf-8", "replace").split("\n"):
        key, _, value = line.partition(" ")
        if key == "parent":
            parents.append(value)
        elif key == "author":
            match = _COMMITTER.fullmatch(value)
            author = match["name"] if match else ""
        elif key == "committer" and committed is None:
            match = _COMMITTER.fullmatch(value)
            if match:
                with contextlib.suppress(OverflowError, OSError, ValueError):
                    seconds = int(match["seconds"])
                    committed = datetime.datetime.fromtimestamp(seconds, datetime.UTC)
    if committed is None:
        raise GitError(f"commit {object_id} has no readable committer date")
    body = message.decode("utf-8", "replace").strip()
    return CommitInfo(
        id=object_id,
        parents=tuple(parents),
        author=author,
        committed=committed,
        subject=" ".join(body.split("\n\n", 1)[0].split()),
        reverts=tuple(_REVERTS.findall(body)),
    )


@dataclass(slots=True)
class CachedRepository:
    """A bare clone of one remote. A partial clone (the default) is shallow, one commit,
    unless history is requested, and fetches file contents only when they are read. A full
    one holds single commits with all their files."""

    path: Path
    fetch_url: str
    runner: GitRunner
    partial: bool = True

    def git(self, *args: str, lazy_fetch: bool = True, stdin: bytes | None = None) -> bytes:
        """Run Git here. Reading a missing object fetches it, unless ``lazy_fetch`` is off."""
        extra = None if lazy_fetch else {"GIT_NO_LAZY_FETCH": "1"}
        return self.runner.run(args, git_dir=self.path, extra_env=extra, stdin=stdin)

    def _text(self, *args: str) -> str:
        return self.git(*args).decode("utf-8", "replace").strip()

    def ensure(self) -> None:
        if not (self.path / "HEAD").is_file():
            self.path.mkdir(parents=True, exist_ok=True)
            self.runner.run(["init", "--bare", "--quiet", "--template=", str(self.path)])
            if self.partial:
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
        if not self.partial:
            if history:
                raise GitError("a full-object cache holds single commits, not history")
            args.append("--depth=1")
        elif history or self.has_history():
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

    def fetch_history(self, ref: str) -> str:
        """Fetch every commit of the history of ``ref`` (a ref or a full SHA), with no trees
        or file contents until read, and return the commit it names. Unlike
        :meth:`resolve_ref`, it fetches a SHA the clone already holds: the clone may be
        shallow, and only a fetch deepens it."""
        self.fetch([f"+{ref}:{_local_ref(ref)}"], history=True)
        return self.peel(_local_ref(ref))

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

    def fetch_history_since(self, ref: str, since: datetime.date) -> str:
        """Fetch the commits and trees, but no file contents, of the history of ``ref`` (a
        ref or a full SHA) back to ``since``, and one commit more, so that every commit
        landed on or after ``since`` can be diffed against its parent locally. Returns the
        commit ``ref`` names. Use a cache of its own: this makes the clone shallow at
        ``since``, which would cut the full history other callers rely on."""
        if not self.partial:
            raise GitError("history is fetched into a partial clone")
        local = _local_ref(ref)
        args = ["fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head"]
        args.append("--filter=blob:none")
        # A day early: Git reads the date in local time, and the walk filters by UTC date.
        start = since - datetime.timedelta(days=1)
        self.git(*args, f"--shallow-since={start.isoformat()}", "origin", f"+{ref}:{local}")
        head = self.peel(local)
        if (self.path / "shallow").exists():
            self.git(*args, "--deepen=1", "origin", f"+{head}:{_LOCAL_PREFIX}pins/{head}")
        return head

    def read_objects(self, object_ids: Sequence[str]) -> dict[str, tuple[str, bytes]]:
        """Objects by ID, as (type, bytes), read in one ``cat-file --batch`` call. Never
        fetches: a missing object is an error."""
        if not object_ids:
            return {}
        if not all(_OBJECT_ID.fullmatch(object_id) for object_id in object_ids):
            raise GitError("object IDs must be full SHA-1 hashes")
        output = self.git(
            "cat-file",
            "--batch",
            lazy_fetch=False,
            stdin="".join(f"{object_id}\n" for object_id in object_ids).encode(),
        )
        objects: dict[str, tuple[str, bytes]] = {}
        position = 0
        for object_id in object_ids:
            end = output.index(b"\n", position)
            header = output[position:end].decode("ascii", "replace").split(" ")
            if len(header) != 3 or header[0] != object_id:
                raise GitError(f"object {object_id} is missing from the cache")
            size = int(header[2])
            objects[object_id] = (header[1], output[end + 1 : end + 1 + size])
            position = end + 1 + size + 1
        return objects

    def read_commits(self, commits: Sequence[str]) -> list[CommitInfo]:
        """Parsed commit headers, in the order given. Never fetches."""
        objects = self.read_objects(commits)
        infos = []
        for commit in commits:
            kind, data = objects[commit]
            if kind != "commit":
                raise GitError(f"{commit} is a {kind}, not a commit")
            infos.append(parse_commit(commit, data))
        return infos

    def changed_files(self, pairs: Sequence[tuple[str, str]]) -> dict[str, list[tuple[str, str]]]:
        """For each (commit, parent) pair, the files that differ as (status, path), with no
        rename detection. Compares trees only, in one call, and never fetches."""
        changes: dict[str, list[tuple[str, str]]] = {commit: [] for commit, _ in pairs}
        if not pairs:
            return changes
        output = self.git(
            "diff-tree",
            "--stdin",
            "-r",
            "--no-renames",
            "--name-status",
            "-z",
            lazy_fetch=False,
            stdin="".join(f"{commit} {parent}\n" for commit, parent in pairs).encode(),
        )
        tokens = output.split(b"\0")
        current: list[tuple[str, str]] | None = None
        index = 0
        while index < len(tokens) - 1:
            token = tokens[index].decode("utf-8", "replace")
            if token in changes:
                current = changes[token]
                index += 1
                continue
            if current is None or len(token) != 1:
                raise GitError(f"unexpected diff-tree output near {token[:50]!r}")
            current.append((token, tokens[index + 1].decode("utf-8", "replace")))
            index += 2
        return changes

    def list_files(self, commit: str) -> list[TreeFile]:
        """Every entry of the commit's tree, recursively, with file sizes. Never fetches, so
        a partial clone, which lacks file contents, fails here."""
        output = self.git("ls-tree", "-r", "-z", "-l", "--full-tree", commit, lazy_fetch=False)
        entries = []
        for record in output.split(b"\0"):
            if not record:
                continue
            meta, _, path = record.partition(b"\t")
            mode, kind, object_id, size = meta.decode("ascii", "replace").split()
            entries.append(
                TreeFile(
                    path=path.decode("utf-8", "replace"),
                    mode=mode,
                    kind=kind,
                    object_id=object_id,
                    size=int(size) if size.isdigit() else None,
                )
            )
        return entries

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
    partial: bool = True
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
                partial=self.partial,
            )
            repository.ensure()
            self._repositories[key] = repository
        return self._repositories[key]
