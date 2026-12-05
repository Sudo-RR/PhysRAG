from __future__ import annotations

import datetime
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
    parse_commit,
)
from support.git_remote import AUTHOR, LocalRemote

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


# History by date, batched reads and full-object caches


@pytest.fixture
def full_cache(tmp_path: Path, remote: LocalRemote) -> RemoteCache:
    return RemoteCache(
        tmp_path / "full",
        protocols=("file",),
        url_map={comparable_url(URL): remote.url},
        partial=False,
    )


def test_history_since_a_date_reaches_one_commit_further(
    remote: LocalRemote, repository: CachedRepository
) -> None:
    old = remote.commit({"a.txt": "0"}, "old", date="2025-06-01T00:00:00Z")
    before = remote.commit({"a.txt": "1"}, "before", date="2025-12-20T00:00:00Z")
    inside = remote.commit({"b.txt": "2"}, "inside", date="2026-01-10T00:00:00Z")
    head = repository.fetch_history_since("refs/heads/main", datetime.date(2026, 1, 1))
    assert head == inside
    assert repository.first_parent_history(head) == [inside, before]
    assert not repository.contains(old)
    assert repository.changed_files([(inside, before)]) == {inside: [("A", "b.txt")]}
    assert repository.fetch_history_since(inside, datetime.date(2026, 1, 1)) == inside


def test_whole_history_deepens_a_shallow_clone_even_for_a_held_commit(
    remote: LocalRemote, repository: CachedRepository
) -> None:
    old = remote.commit({"a.txt": "0"}, "old", date="2025-06-01T00:00:00Z")
    before = remote.commit({"a.txt": "1"}, "before", date="2025-12-20T00:00:00Z")
    inside = remote.commit({"b.txt": "2"}, "inside", date="2026-01-10T00:00:00Z")
    repository.fetch_history_since("refs/heads/main", datetime.date(2026, 1, 1))
    assert repository.contains(inside)
    assert not repository.contains(old)
    assert repository.fetch_history(inside) == inside
    assert repository.first_parent_history(inside) == [inside, before, old]
    assert not (repository.path / "shallow").exists()
    newer = remote.commit({"b.txt": "3"}, "newer", date="2026-01-11T00:00:00Z")
    assert repository.fetch_history("refs/heads/main") == newer


def test_history_of_a_young_repository_is_complete(
    remote: LocalRemote, repository: CachedRepository
) -> None:
    first = remote.commit({"a.txt": "1"}, date="2026-02-01T00:00:00Z")
    second = remote.commit({"a.txt": "2"}, date="2026-02-02T00:00:00Z")
    assert repository.fetch_history_since("refs/heads/main", datetime.date(2026, 1, 1)) == second
    assert repository.first_parent_history(second) == [second, first]
    assert not (repository.path / "shallow").exists()


def test_commits_are_parsed_in_one_batch(remote: LocalRemote, repository: CachedRepository) -> None:
    first = remote.commit({"a.txt": "1"}, "feat: one\n\nbody", date="2026-01-02T03:04:05Z")
    second = remote.commit(
        {"a.txt": "2"},
        f'Revert "feat: one"\nsecond line\n\nThis reverts commit {first}.',
        author="Bot [bot]",
    )
    repository.fetch_history_since("refs/heads/main", datetime.date(2026, 1, 1))
    one, two = repository.read_commits([first, second])
    assert (one.parents, one.subject, one.author, one.reverts) == ((), "feat: one", AUTHOR, ())
    assert one.committed == datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.UTC)
    assert (two.parents, two.subject, two.author, two.reverts) == (
        (first,),
        'Revert "feat: one" second line',
        "Bot [bot]",
        (first,),
    )


def test_batched_reads_refuse_bad_and_missing_objects(
    remote: LocalRemote, repository: CachedRepository
) -> None:
    commit = remote.commit({"a.txt": "1"})
    repository.resolve_ref("refs/heads/main")
    assert repository.read_objects([]) == {}
    assert repository.changed_files([]) == {}
    with pytest.raises(GitError, match="full SHA-1"):
        repository.read_objects(["HEAD"])
    with pytest.raises(GitError, match="missing from the cache"):
        repository.read_objects(["0" * 40])
    with pytest.raises(GitError, match="is a tree, not a commit"):
        repository.read_commits([repository.tree(commit)])


def test_unexpected_diff_output_is_refused(
    repository: CachedRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(CachedRepository, "git", lambda *_args, **_kwargs: b"weird\0path\0")
    with pytest.raises(GitError, match="unexpected diff-tree output"):
        repository.changed_files([("a" * 40, "b" * 40)])


@pytest.mark.parametrize(
    "header",
    [
        b"tree t\nauthor A <a@b> 1 +0000\n",
        b"tree t\ncommitter C <c@d> not-a-date +0000\n",
        b"tree t\ncommitter C <c@d> 99999999999999999999 +0000\n",
    ],
)
def test_commits_without_a_readable_date_are_refused(header: bytes) -> None:
    with pytest.raises(GitError, match="no readable committer date"):
        parse_commit("c" * 40, header + b"\nsubject\n")


def test_full_cache_reads_whole_trees_without_fetching(
    remote: LocalRemote, full_cache: RemoteCache
) -> None:
    remote.commit({"Lib/A.lean": "theorem a : True := trivial\n", "big.bin": b"\0" * 10})
    commit = remote.symlink("Lib/link.lean", "A.lean")
    repository = full_cache.repository(URL)
    assert repository.resolve_ref("refs/heads/main") == commit
    assert (repository.path / "shallow").exists()
    assert not repository.has_history()
    files = {entry.path: entry for entry in repository.list_files(commit)}
    assert sorted(files) == ["Lib/A.lean", "Lib/link.lean", "big.bin"]
    assert (files["Lib/A.lean"].mode, files["Lib/A.lean"].size) == ("100644", 28)
    assert files["Lib/link.lean"].mode == "120000"
    objects = repository.read_objects([files["Lib/A.lean"].object_id, files["big.bin"].object_id])
    assert objects[files["Lib/A.lean"].object_id] == ("blob", b"theorem a : True := trivial\n")
    assert objects[files["big.bin"].object_id] == ("blob", b"\0" * 10)


def test_full_cache_holds_no_history(remote: LocalRemote, full_cache: RemoteCache) -> None:
    remote.commit()
    repository = full_cache.repository(URL)
    with pytest.raises(GitError, match="single commits, not history"):
        repository.resolve_ref("refs/heads/main", history=True)
    with pytest.raises(GitError, match="partial clone"):
        repository.fetch_history_since("refs/heads/main", datetime.date(2026, 1, 1))


def test_submodule_entries_have_no_size(remote: LocalRemote, full_cache: RemoteCache) -> None:
    remote.commit({"a.txt": "1"})
    remote.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},vendored")
    remote.git("commit", "--quiet", "-m", "add a submodule entry")
    repository = full_cache.repository(URL)
    commit = repository.resolve_ref("refs/heads/main")
    entries = {entry.path: entry for entry in repository.list_files(commit)}
    assert (entries["vendored"].kind, entries["vendored"].size) == ("commit", None)
