import io
import os
import subprocess
from pathlib import Path

import pytest
from rag_repo.core import repository

URL = "https://github.com/example/project.git"


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env.update(
        GIT_AUTHOR_NAME="Test",
        GIT_AUTHOR_EMAIL="test@example.com",
        GIT_COMMITTER_NAME="Test",
        GIT_COMMITTER_EMAIL="test@example.com",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
    )
    return subprocess.run(["git", *args], cwd=root, env=env, check=True, capture_output=True)


@pytest.fixture
def managed(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-b", "main")
    (source / "file.txt").write_text("first\n", encoding="utf-8")
    git(source, "add", ".")
    git(source, "commit", "-m", "first")
    root = tmp_path / "volume"
    root.mkdir()
    original = repository._git

    def local_transport(directory, *args, **kwargs):
        if args[0] == "clone":
            git(
                directory,
                "clone",
                "--no-checkout",
                "--no-recurse-submodules",
                str(source),
                str(root),
            )
            git(root, "remote", "set-url", "origin", URL)
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if args[0] == "fetch":
            git(root, "fetch", "--no-tags", "--no-recurse-submodules", str(source), "HEAD")
            return subprocess.CompletedProcess(args, 0, b"", b"")
        return original(directory, *args, **kwargs)

    monkeypatch.setattr(repository, "_git", local_transport)
    return source, root


def commit(source, contents):
    (source / "file.txt").write_text(contents, encoding="utf-8")
    git(source, "add", "file.txt")
    git(source, "commit", "-m", "change")


def test_clone_and_fast_forward_without_running_hooks(managed):
    source, root = managed
    repository.sync_repository(root, URL)
    assert (root / "file.txt").read_text(encoding="utf-8") == "first\n"
    marker = root / ".git" / "hook-ran"
    hook = root / ".git" / "hooks" / "post-merge"
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n", encoding="utf-8")
    hook.chmod(0o755)
    commit(source, "second\n")
    repository.sync_repository(root, URL)
    assert (root / "file.txt").read_text(encoding="utf-8") == "second\n"
    assert not marker.exists()


def test_sync_fetches_the_validated_url_not_the_mutable_origin_name(managed, monkeypatch):
    _, root = managed
    repository.sync_repository(root, URL)
    original = repository._git
    fetches = []

    def record_fetch(directory, *args, **kwargs):
        if args[0] == "fetch":
            fetches.append(args)
        return original(directory, *args, **kwargs)

    monkeypatch.setattr(repository, "_git", record_fetch)
    repository.sync_repository(root, URL)

    assert fetches == [("fetch", "--no-tags", "--no-recurse-submodules", URL, "HEAD")]


@pytest.mark.parametrize(
    "url",
    [
        "file:///repo",
        "/repo",
        "http://github.com/x/y",
        "https://u:p@github.com/x/y",
        "https://github.com/x/y?token=secret",
        "https://github.com.evil/x/y",
        "https://github.com/x/y/extra",
        "https://github.com/../repo",
    ],
)
def test_reject_unsafe_urls(tmp_path, url):
    with pytest.raises(ValueError, match="public GitHub HTTPS"):
        repository.sync_repository(tmp_path, url)


def test_reject_dirty_and_ignored_files(managed):
    source, root = managed
    (source / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    git(source, "add", ".gitignore")
    git(source, "commit", "-m", "ignore")
    repository.sync_repository(root, URL)
    (root / "ignored.txt").write_text("keep", encoding="utf-8")
    commit(source, "second\n")
    with pytest.raises(ValueError, match="local changes"):
        repository.sync_repository(root, URL)
    assert (root / "ignored.txt").read_text() == "keep"
    assert (root / "file.txt").read_text() == "first\n"


def test_reject_origin_and_git_config_changes(managed):
    _, root = managed
    repository.sync_repository(root, URL)
    git(root, "remote", "set-url", "origin", "https://github.com/example/other.git")
    with pytest.raises(ValueError, match="origin does not match"):
        repository.sync_repository(root, URL)
    git(root, "remote", "set-url", "origin", URL)
    git(root, "config", "core.fsmonitor", "evil-command")
    with pytest.raises(ValueError, match="unsupported Git configuration"):
        repository.sync_repository(root, URL)


def test_reject_non_fast_forward(managed):
    source, root = managed
    repository.sync_repository(root, URL)
    commit(root, "local commit\n")
    commit(source, "remote commit\n")
    with pytest.raises(ValueError, match="not a fast-forward"):
        repository.sync_repository(root, URL)
    assert (root / "file.txt").read_text() == "local commit\n"


def test_reject_symlink_tree_before_checkout(managed):
    source, root = managed
    git(
        source,
        "update-index",
        "--add",
        "--cacheinfo",
        "120000",
        git(source, "hash-object", "-w", "file.txt").stdout.decode().strip(),
        "link",
    )
    git(source, "commit", "-m", "symlink")
    with pytest.raises(ValueError, match="symbolic link or submodule"):
        repository.sync_repository(root, URL)
    assert not (root / "file.txt").exists()


def test_reject_submodule_before_update(managed):
    source, root = managed
    repository.sync_repository(root, URL)
    commit_id = git(source, "rev-parse", "HEAD").stdout.decode().strip()
    git(source, "update-index", "--add", "--cacheinfo", "160000", commit_id, "submodule")
    git(source, "commit", "-m", "submodule")
    with pytest.raises(ValueError, match="symbolic link or submodule"):
        repository.sync_repository(root, URL)
    assert not (root / "submodule").exists()
    assert (root / "file.txt").read_text() == "first\n"


def test_reject_existing_filesystem_symlink(managed):
    _, root = managed
    repository.sync_repository(root, URL)
    try:
        (root / "link").symlink_to(root / "file.txt")
    except OSError:
        pytest.skip("Symlink creation unavailable")
    with pytest.raises(ValueError, match="symbolic link"):
        repository.sync_repository(root, URL)


def test_transport_disables_prompts_hooks_and_local_protocol(tmp_path, monkeypatch):
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    repository._git(tmp_path, "fetch", "origin", "HEAD")
    command, options = calls[0]
    assert "protocol.file.allow=never" in command
    assert "http.followRedirects=false" in command
    assert f"core.hooksPath={os.devnull}" in command
    assert options["env"]["GIT_TERMINAL_PROMPT"] == "0"
    assert options["env"]["GIT_ALLOW_PROTOCOL"] == "https"


def test_discover_local_direct_and_immediate_children(tmp_path):
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.mkdir()
    b.mkdir()
    git(a, "init")
    git(b, "init")
    (tmp_path / "not-a-repository").mkdir()
    children = repository.discover_repositories(tmp_path)
    assert [repo.label for repo in children] == ["a", "b"]
    assert len({repo.identity for repo in children}) == 2
    direct = repository.discover_repositories(a)
    assert direct == (children[0],)
    assert direct[0].url is None


def test_discover_hybrid_combines_local_and_unavailable_managed_repository(tmp_path):
    local = tmp_path / "local"
    managed = tmp_path / "managed"
    local.mkdir()
    managed.mkdir()
    git(local, "init")

    repositories = repository.discover_repositories(managed, single_url=URL, local_root=local)

    assert [item.label for item in repositories] == ["local", "example/project"]
    assert repositories[0].url is None
    assert repositories[0].path == local
    assert repositories[1].url == URL
    assert repositories[1].path == managed
    assert not repositories[1].available


def test_discover_hybrid_enforces_combined_repository_limit(tmp_path):
    local = tmp_path / "local"
    managed = tmp_path / "managed"
    local.mkdir()
    managed.mkdir()
    for index in range(repository.MAX_REPOSITORIES):
        (local / f"repo-{index}" / ".git").mkdir(parents=True)

    with pytest.raises(ValueError, match=f"at most {repository.MAX_REPOSITORIES}"):
        repository.discover_repositories(managed, single_url=URL, local_root=local)


def test_discover_hybrid_requires_a_managed_url(tmp_path):
    local = tmp_path / "local"
    managed = tmp_path / "managed"
    local.mkdir()
    managed.mkdir()

    with pytest.raises(ValueError, match="Hybrid repository mode requires"):
        repository.discover_repositories(managed, local_root=local)


def test_discover_managed_is_read_only_and_stable(tmp_path, monkeypatch):
    other = "https://github.com/other/project.git"
    monkeypatch.setattr(repository, "_git", lambda *args: pytest.fail("unexpected git"))
    first = repository.discover_repositories(tmp_path, urls=f"{URL}, {other}")
    second = repository.discover_repositories(tmp_path, urls=f"{other},{URL}")
    assert first[0] == second[1]
    assert first[0].identity != first[1].identity
    assert first[0].path.parent == tmp_path
    assert not first[0].available
    assert list(tmp_path.iterdir()) == []
    single = repository.discover_repositories(tmp_path, single_url=URL)
    assert single[0].path == tmp_path
    assert single[0].identity == first[0].identity


def test_discover_managed_clone_marks_mismatched_origin_unavailable(managed):
    _, root = managed
    repository.sync_repository(root, URL)

    changed_url = "https://github.com/example/other.git"
    (selected,) = repository.discover_repositories(root, single_url=changed_url)

    assert selected.identity != repository.discover_repositories(root, single_url=URL)[0].identity
    assert not selected.available


@pytest.mark.parametrize("unsafe_config", ["oversized", "directory"])
def test_discovery_rejects_unsafe_git_config_before_running_git(
    managed, monkeypatch, unsafe_config
):
    _, root = managed
    repository.sync_repository(root, URL)
    config = root / ".git" / "config"
    config.unlink()
    if unsafe_config == "oversized":
        config.write_bytes(b"x" * (repository.MAX_GIT_CONFIG_BYTES + 1))
    else:
        config.mkdir()

    monkeypatch.setattr(repository, "_git", lambda *args, **kwargs: pytest.fail("unexpected Git"))
    (selected,) = repository.discover_repositories(root, single_url=URL)

    assert not selected.available


def test_git_access_timeout_is_reported_without_output(tmp_path, monkeypatch):
    class TimedOutProcess:
        stdout = io.BytesIO()
        stderr = io.BytesIO()
        returncode = None

        def wait(self, timeout=None):
            if timeout is not None:
                raise subprocess.TimeoutExpired("git", timeout)
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: TimedOutProcess())
    with pytest.raises(RuntimeError, match="timed out"):
        repository._git(tmp_path, "config", timeout=1, max_output_bytes=10)


def test_git_bounded_capture_stops_when_output_limit_is_exceeded(tmp_path, monkeypatch):
    class LargeOutputProcess:
        stdout = io.BytesIO(b"12345")
        stderr = io.BytesIO()
        returncode = 0

        def wait(self, timeout=None):
            return self.returncode

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = -9

    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: LargeOutputProcess())
    with pytest.raises(ValueError, match="output exceeds"):
        repository._git(tmp_path, "config", timeout=1, max_output_bytes=4)


@pytest.mark.parametrize(
    ("single", "multiple", "message"),
    [
        (URL, URL, "either"),
        ("", f"{URL},", "public GitHub HTTPS"),
        ("", f"{URL},https://github.com/EXAMPLE/project", "unique"),
        ("", ",".join(f"https://github.com/a/p{i}" for i in range(33)), "at most"),
        ("", "https://github.com/a/..git", "public GitHub HTTPS"),
    ],
)
def test_invalid_managed_configuration(single, multiple, message):
    with pytest.raises(ValueError, match=message):
        repository.configured_urls(single, multiple)


def test_configured_sync_selects_exactly_one_and_single_is_compatible(tmp_path, monkeypatch):
    other = "https://github.com/other/project.git"
    calls = []
    monkeypatch.setattr(repository, "sync_repository", lambda path, url: calls.append((path, url)))
    with pytest.raises(ValueError, match="Select one"):
        repository.sync_configured_repository(tmp_path, urls=f"{URL},{other}")
    with pytest.raises(ValueError, match="not configured"):
        repository.sync_configured_repository(
            tmp_path, urls=f"{URL},{other}", selected_url="https://github.com/bad/url"
        )
    assert not list(tmp_path.iterdir())
    repository.sync_configured_repository(tmp_path, urls=f"{URL},{other}", selected_url=other)
    selected = repository.discover_repositories(tmp_path, urls=f"{URL},{other}")[1]
    assert calls == [(selected.path, other)]
    assert selected.path.is_dir()
    repository.sync_configured_repository(tmp_path, single_url=URL)
    assert calls[-1] == (tmp_path, URL)


def test_multi_sync_clones_and_updates_only_selected_repository(tmp_path, monkeypatch):
    root = tmp_path / "volume"
    root.mkdir()
    sources = {}
    for name in ("one", "two"):
        source = tmp_path / name
        source.mkdir()
        git(source, "init", "-b", "main")
        (source / "file.txt").write_text(name, encoding="utf-8")
        git(source, "add", "file.txt")
        git(source, "commit", "-m", "initial")
        sources[f"https://github.com/example/{name}.git"] = source

    original = repository._git

    def local_transport(directory, *args, **kwargs):
        if args[0] == "clone":
            url, destination = args[-2:]
            git(directory, "clone", "--no-checkout", str(sources[url]), destination)
            git(Path(destination), "remote", "set-url", "origin", url)
            return subprocess.CompletedProcess(args, 0, b"", b"")
        if args[0] == "fetch":
            url = git(directory, "remote", "get-url", "origin").stdout.decode().strip()
            git(directory, "fetch", "--no-tags", str(sources[url]), "HEAD")
            return subprocess.CompletedProcess(args, 0, b"", b"")
        return original(directory, *args, **kwargs)

    monkeypatch.setattr(repository, "_git", local_transport)
    urls = ",".join(sources)
    for url in sources:
        repository.sync_configured_repository(root, urls=urls, selected_url=url)
    one, two = repository.discover_repositories(root, urls=urls)
    assert one.available and two.available
    (two.path / "local.txt").write_text("keep", encoding="utf-8")
    commit(sources[one.url], "updated\n")
    repository.sync_configured_repository(root, urls=urls, selected_url=one.url)
    assert (one.path / "file.txt").read_text(encoding="utf-8") == "updated\n"
    assert (two.path / "local.txt").read_text(encoding="utf-8") == "keep"


def test_managed_sync_never_uses_symlink_destination(tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    path = repository.discover_repositories(root, urls=URL)[0].path
    try:
        path.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    monkeypatch.setattr(repository, "_git", lambda *args: pytest.fail("unexpected git"))
    with pytest.raises(ValueError, match="symbolic link"):
        repository.sync_configured_repository(root, urls=URL, selected_url=URL)
    assert not list(target.iterdir())


def test_cli_requires_explicit_selection(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(repository.sys, "argv", ["repository", str(tmp_path)])
    monkeypatch.delenv("REPOSITORY_URL", raising=False)
    monkeypatch.setenv("REPOSITORY_URLS", URL)
    monkeypatch.delenv("REPOSITORY_SYNC_URL", raising=False)
    assert repository.main() == 1
    assert "Select one configured URL" in capsys.readouterr().err
