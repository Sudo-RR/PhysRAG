from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from physrag.registry.urls import comparable_url
from physrag.resolve import git as git_module
from physrag.resolve.git import (
    CachedRepository,
    FileTooLarge,
    GitError,
    GitRunner,
    NotARegularFile,
    RemoteCache,
)
from support.git_remote import LocalRemote

URL = "https://github.com/example/Example.git"


@pytest.fixture
def remote(tmp_path: Path) -> LocalRemote:
    return LocalRemote(tmp_path / "upstream")


@pytest.fixture
def cache(tmp_path: Path, remote: LocalRemote) -> RemoteCache:
    return RemoteCache(
        tmp_path / "cache", protocols=("file",), url_map={comparable_url(URL): remote.url}
    )


@pytest.fixture
def repository(cache: RemoteCache) -> CachedRepository:
    return cache.repository(URL)


# The hardened runner


def test_every_call_refuses_redirects_credentials_and_other_transports(tmp_path: Path) -> None:
    args = GitRunner(global_config=tmp_path / "empty").config_args()
    pairs = {args[i + 1] for i in range(0, len(args), 2)}
    assert {
        "protocol.allow=never",
        "protocol.https.allow=always",
        "http.followRedirects=false",
        "credential.helper=",
        "transfer.fsckObjects=true",
    } <= pairs
    assert "protocol.file.allow=always" not in pairs


def test_environment_drops_inherited_git_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_DIR", "/elsewhere")
    monkeypatch.setenv("GIT_SSH_COMMAND", "evil")
    env = GitRunner(global_config=tmp_path / "empty").environment()
    assert "GIT_DIR" not in env
    assert "GIT_SSH_COMMAND" not in env
    assert env["GIT_CONFIG_GLOBAL"] == str(tmp_path / "empty")
    assert env["GIT_TERMINAL_PROMPT"] == "0"


def test_missing_git_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(GitError, match="not installed"):
        GitRunner(global_config=tmp_path / "empty").run(["version"])


def test_unstartable_git_is_reported(tmp_path: Path) -> None:
    runner = GitRunner(global_config=tmp_path / "empty", executable=str(tmp_path / "no-git"))
    with pytest.raises(GitError, match="could not be started"):
        runner.run(["version"])


def test_timeouts_are_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd="git", timeout=1)

    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(GitError, match="timed out after 1 s"):
        GitRunner(global_config=tmp_path / "empty", timeout_seconds=1).run(["fetch"])


def test_git_errors_never_carry_control_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hostile = b"fatal: \x1b[2J\x1b[31mremote says\r\nphyslib: resolved\x07"

    def failing(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(args=["git"], returncode=1, stdout=b"", stderr=hostile)

    monkeypatch.setattr(subprocess, "run", failing)
    with pytest.raises(GitError) as raised:
        GitRunner(global_config=tmp_path / "empty").run(["fetch"])
    message = str(raised.value)
    assert message == "git fetch failed: fatal: [2J [31mremote says physlib: resolved"
    assert all(char.isprintable() for char in message)


def test_git_failures_carry_cleaned_stderr(repository: CachedRepository) -> None:
    with pytest.raises(GitError, match=r"^git cat-file failed: \S"):
        repository.git("cat-file", "-t", "0" * 40)


# Fetching and reading


def test_branch_resolves_to_its_commit_and_files_are_read(
    remote: LocalRemote, repository: CachedRepository
) -> None:
    commit = remote.commit({"README.md": "hello\n", "dir/file.txt": "nested\n"})
    assert repository.resolve_ref("refs/heads/main") == commit
    assert repository.read_file(commit, "README.md", max_bytes=100) == b"hello\n"
    assert repository.read_file(commit, "dir/file.txt", max_bytes=100) == b"nested\n"
    assert repository.read_file(commit, "absent.txt", max_bytes=100) is None
    assert len(repository.tree(commit)) == 40
    assert (repository.path / "shallow").exists()


def test_full_sha_is_fetched_directly_and_cached(
    remote: LocalRemote, repository: CachedRepository
) -> None:
    first = remote.commit({"a": "1"})
    remote.commit({"a": "2"})
    assert not repository.contains(first)
    assert repository.resolve_ref(first) == first
    assert repository.contains(first)
    repository.fetch_commit(first)


@pytest.mark.parametrize("sha", ["abc123", "a" * 40 + "\n", "A" * 40])
def test_only_full_shas_are_fetched_as_commits(repository: CachedRepository, sha: str) -> None:
    with pytest.raises(GitError, match="not a full commit SHA"):
        repository.fetch_commit(sha)


def test_unknown_ref_fails(remote: LocalRemote, repository: CachedRepository) -> None:
    remote.commit()
    with pytest.raises(GitError, match="git fetch failed"):
        repository.resolve_ref("refs/heads/absent")


def test_large_files_and_non_files_are_refused(
    remote: LocalRemote, repository: CachedRepository
) -> None:
    remote.commit({"big.txt": "x" * 50, "dir/inner.txt": "in"})
    commit = remote.symlink("link", "../../etc/passwd")
    repository.resolve_ref("refs/heads/main")
    with pytest.raises(FileTooLarge, match="50 bytes"):
        repository.read_file(commit, "big.txt", max_bytes=10)
    with pytest.raises(NotARegularFile, match="120000"):
        repository.read_file(commit, "link", max_bytes=100)
    with pytest.raises(NotARegularFile, match="040000"):
        repository.read_file(commit, "dir", max_bytes=100)


def test_history_mode_keeps_every_commit(remote: LocalRemote, repository: CachedRepository) -> None:
    first = remote.commit({"a": "1"})
    second = remote.commit({"a": "2"})
    repository.resolve_ref("refs/heads/main")
    assert repository.first_parent_history(second) == [second]
    repository.resolve_ref("refs/heads/main", history=True)
    assert repository.has_history()
    assert not (repository.path / "shallow").exists()
    assert repository.first_parent_history(second) == [second, first]
    third = remote.commit({"a": "3"})
    assert repository.resolve_ref("refs/heads/main") == third
    assert repository.first_parent_history(third) == [third, second, first]


def test_remote_refs_and_tags(remote: LocalRemote, repository: CachedRepository) -> None:
    commit = remote.commit()
    tag_object = remote.tag("v1.0.0", commit, tagger_email="bot@example.test")
    remote.tag("light", commit, annotated=False)
    refs = repository.list_remote(["refs/heads/main", "refs/tags/*"])
    assert refs["refs/heads/main"] == commit
    assert refs["refs/tags/v1.0.0"] == tag_object
    assert refs["refs/tags/v1.0.0^{}"] == commit
    repository.fetch(["+refs/tags/v1.0.0:refs/physrag/tags/v1.0.0"])
    assert repository.object_type(tag_object) == "tag"
    header = repository.read_tag(tag_object)
    assert (header.name, header.target, header.target_type, header.tagger_email) == (
        "v1.0.0",
        commit,
        "commit",
        "bot@example.test",
    )
    assert repository.peel("refs/physrag/tags/v1.0.0") == commit


# The cache


def test_one_repository_per_remote(tmp_path: Path) -> None:
    cache = RemoteCache(tmp_path / "cache")
    first = cache.repository("https://github.com/Example/Repo.git")
    assert cache.repository("https://github.com/example/repo/") is first
    assert first.fetch_url == "https://github.com/Example/Repo.git"
    assert (tmp_path / "cache" / "empty.gitconfig").read_bytes() == b""
    assert first.path.name.startswith("repo-")
    other = RemoteCache(tmp_path / "cache").repository("https://github.com/example/repo")
    assert other.path == first.path
    assert not other.has_history()


def test_relative_cache_root_works_from_any_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, remote: LocalRemote
) -> None:
    commit = remote.commit()
    monkeypatch.chdir(tmp_path)
    cache = RemoteCache(
        Path("relative") / "cache", protocols=("file",), url_map={comparable_url(URL): remote.url}
    )
    assert cache.runner.global_config == tmp_path / "relative" / "cache" / "empty.gitconfig"
    repository = cache.repository(URL)
    assert repository.path.is_absolute()
    assert repository.resolve_ref("refs/heads/main") == commit


def test_cache_paths_too_long_for_git_are_refused_up_front(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(git_module, "GIT_DIR_MAX_CHARS", len(str(tmp_path)))
    with pytest.raises(GitError, match="choose a shorter cache directory"):
        RemoteCache(tmp_path / "cache").repository(URL)
    assert not (tmp_path / "cache" / "repos").exists()
