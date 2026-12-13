import os
import subprocess
import sys
from pathlib import Path

import pytest

from repo_rag.scanner import index_is_current, repository_state, scan_repository


def test_scans_supported_files_respects_ignores_and_secrets(repository):
    (repository / "Dockerfile").write_text("FROM example\n", encoding="utf-8")
    (repository / "binary.md").write_bytes(b"content\0binary")
    (repository / ".env.production").write_text("credential", encoding="utf-8")
    (repository / "credentials.json").write_text('{"token": "private"}', encoding="utf-8")
    (repository / "node_modules").mkdir()
    (repository / "node_modules" / "package.json").write_text("{}", encoding="utf-8")
    result = scan_repository(repository)
    assert {file.path for file in result.files} == {"README.md", "module.cs", "Dockerfile"}
    assert any("binary.md: binary" in item for item in result.skipped)
    assert result.revision is None


def test_scans_requirements_txt_but_not_other_text_files(repository):
    (repository / "requirements.txt").write_text("example==1.0\n", encoding="utf-8")
    (repository / "notes.txt").write_text("not indexed\n", encoding="utf-8")
    (repository / "ignored" / "requirements.txt").write_text("ignored==1.0\n", encoding="utf-8")

    result = scan_repository(repository)

    assert "requirements.txt" in {file.path for file in result.files}
    assert "notes.txt" not in {file.path for file in result.files}
    assert "ignored/requirements.txt" not in {file.path for file in result.files}


def test_requirements_txt_with_suspected_secret_is_skipped(repository):
    (repository / "requirements.txt").write_text(
        'api_key = "synthetic-value-1234"\n', encoding="utf-8"
    )

    result = scan_repository(repository)

    assert "requirements.txt" not in {file.path for file in result.files}
    assert "requirements.txt: suspected secret" in result.skipped


@pytest.mark.parametrize(
    "requirement",
    [
        "--index-url https://ci-user:synthetic-password@packages.example/simple",
        "package @ git+https://synthetic-token@packages.example/project.git",
        "package @ https://packages.example/package.whl?access_token=synthetic-token",
        "package @ https://packages.example/package.whl?private_token=synthetic-token",
        "package @ https://packages.example/package.whl?%74oken=synthetic-token",
        "package @ https://packages.example/package.whl?download=1",
    ],
)
def test_requirements_txt_with_url_credentials_is_skipped(repository, requirement):
    (repository / "requirements.txt").write_text(requirement + "\n", encoding="utf-8")

    result = scan_repository(repository)

    assert "requirements.txt" not in {file.path for file in result.files}
    assert "requirements.txt: suspected secret" in result.skipped
    assert requirement not in "\n".join(result.skipped)


@pytest.mark.parametrize(
    "content",
    [
        "-----BEGIN PRIVATE KEY-----\nfixture\n",
        "AKIA" + "A" * 16,
        "ghp_" + "A" * 36,
        "github_pat_" + "A" * 22,
        'api_key = "synthetic-value-1234"',
        '{"password": "synthetic-value-1234"}',
    ],
)
def test_suspected_secret_skips_entire_file_without_reporting_value(repository, content):
    (repository / "source.py").write_text(content, encoding="utf-8")
    result = scan_repository(repository)
    assert "source.py" not in {file.path for file in result.files}
    assert "source.py: suspected secret" in result.skipped
    assert content not in "\n".join(result.skipped)


def test_secret_references_and_short_examples_remain_indexable(repository):
    (repository / "config.py").write_text(
        'api_key = os.environ["API_KEY"]\npassword = "short"\n', encoding="utf-8"
    )
    assert "config.py" in {file.path for file in scan_repository(repository).files}


def test_secret_value_in_filename_is_redacted_from_skip_report(repository):
    value = "synthetic-value-1234"
    (repository / f"{value}.py").write_text(f'api_key = "{value}"', encoding="utf-8")
    (repository / f"{value}.md").write_bytes(b"binary\0")
    result = scan_repository(repository)
    assert "[redacted].py: suspected secret" in result.skipped
    assert "[redacted].md: binary content" in result.skipped
    assert value not in "\n".join(result.skipped)


def test_skip_details_are_withheld_when_secret_redaction_limit_is_exceeded(repository, monkeypatch):
    monkeypatch.setattr("repo_rag.scanner.MAX_REDACTION_VALUES", 1)
    (repository / "credentials.py").write_text(
        'api_key = "synthetic-value-1234"\npassword = "synthetic-value-5678"\n',
        encoding="utf-8",
    )
    (repository / "later.py").write_text("AKIA" + "A" * 16, encoding="utf-8")
    result = scan_repository(repository)
    assert len(result.skipped) == 2
    assert all("details withheld" in item for item in result.skipped)
    assert not {"credentials.py", "later.py"} & {file.path for file in result.files}


def test_outside_symlink_is_not_read(repository, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("not allowed", encoding="utf-8")
    link = repository / "linked.md"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    result = scan_repository(repository)
    assert "linked.md" not in {file.path for file in result.files}
    assert any("linked.md: symbolic link" in item for item in result.skipped)


def test_fingerprint_changes_with_source_and_untracked_files(repository):
    initial = scan_repository(repository)
    (repository / "README.md").write_text("changed", encoding="utf-8")
    changed = scan_repository(repository)
    assert changed.fingerprint != initial.fingerprint
    (repository / "added.py").write_text("print('new')", encoding="utf-8")
    assert scan_repository(repository).fingerprint != changed.fingerprint


def test_rejects_non_root_and_non_git(tmp_path, repository):
    subdir = repository / "nested"
    subdir.mkdir()
    with pytest.raises(ValueError, match="root"):
        scan_repository(subdir)
    with pytest.raises(RuntimeError, match="Git repository access failed"):
        scan_repository(tmp_path)


def test_revision_is_reported(repository):
    subprocess.run(
        [
            "git",
            "-C",
            str(repository),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )
    assert len(scan_repository(repository).revision) == 40


def test_fast_check_does_not_read_unchanged_sources(repository, monkeypatch):
    scan = scan_repository(repository)

    def no_source_reads(*args, **kwargs):
        pytest.fail("A fast check must not open source files")

    monkeypatch.setattr(Path, "open", no_source_reads)
    assert index_is_current(repository, {"file_state": scan.file_state})


@pytest.mark.parametrize("change", ["edit", "add", "delete", "rename", "ignore", "binary"])
def test_fast_check_detects_file_selection_and_metadata_changes(repository, change):
    initial = repository_state(repository)
    if change == "edit":
        path = repository / "README.md"
        timestamp = path.stat().st_mtime_ns
        path.write_text("changed content of similar length", encoding="utf-8")
        os.utime(path, ns=(timestamp, timestamp))
    elif change == "add":
        (repository / "untracked.py").write_text("new", encoding="utf-8")
    elif change == "delete":
        (repository / "README.md").unlink()
    elif change == "rename":
        (repository / "README.md").rename(repository / "renamed.md")
    elif change == "ignore":
        (repository / "untracked.py").write_text("new", encoding="utf-8")
        initial = repository_state(repository)
        (repository / ".gitignore").write_text("*.py\n", encoding="utf-8")
    else:
        (repository / "binary.md").write_bytes(b"content\0binary")
        initial = repository_state(repository)
        (repository / "binary.md").write_text("now text", encoding="utf-8")
    assert repository_state(repository) != initial


def test_fast_check_skips_symlink_parent_and_worktrees(repository, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "file.md").write_text("private", encoding="utf-8")
    link = repository / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation unavailable")
    subprocess.run(
        [
            "git",
            "-C",
            str(repository),
            "update-index",
            "--add",
            "--cacheinfo",
            "100644",
            "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391",
            "linked/file.md",
        ],
        check=True,
    )
    initial = repository_state(repository)
    (outside / "file.md").write_text("changed outside", encoding="utf-8")
    worktree = repository / ".worktrees"
    worktree.mkdir()
    (worktree / "copy.md").write_text("duplicate", encoding="utf-8")
    assert repository_state(repository) == initial
    assert "linked/file.md" not in {file.path for file in scan_repository(repository).files}


def test_legacy_index_uses_content_check(repository):
    original = scan_repository(repository)
    assert index_is_current(repository, {"fingerprint": original.fingerprint})
    (repository / "README.md").write_text("changed", encoding="utf-8")
    assert not index_is_current(repository, {"fingerprint": original.fingerprint})


def test_repository_scan_limits_fail_explicitly(repository, monkeypatch):
    monkeypatch.setattr("repo_rag.scanner.MAX_REPOSITORY_FILES", 1)
    with pytest.raises(ValueError, match="candidate files"):
        scan_repository(repository)
    monkeypatch.setattr("repo_rag.scanner.MAX_REPOSITORY_FILES", 100)
    monkeypatch.setattr("repo_rag.scanner.MAX_REPOSITORY_BYTES", 1)
    with pytest.raises(ValueError, match="indexed bytes"):
        scan_repository(repository)


def test_git_listing_limits_include_unsupported_paths(repository, monkeypatch):
    (repository / "unindexed.bin").write_bytes(b"x")
    monkeypatch.setattr("repo_rag.scanner.MAX_GIT_LIST_BYTES", 1)
    with pytest.raises(ValueError, match="listing exceeds .* bytes"):
        repository_state(repository)
    monkeypatch.setattr("repo_rag.scanner.MAX_GIT_LIST_BYTES", 100_000)
    monkeypatch.setattr("repo_rag.scanner.MAX_GIT_LIST_PATHS", 1)
    with pytest.raises(ValueError, match="listing exceeds .* paths"):
        repository_state(repository)


def test_git_listing_drains_large_stderr_without_hanging(tmp_path):
    script = """
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "src"))
import repo_rag.scanner as scanner
real_popen = subprocess.Popen
def fake_popen(command, **kwargs):
    code = "import sys; sys.stderr.write('e' * 200000); sys.stderr.flush(); " + sys.argv[1]
    return real_popen([sys.executable, "-c", code], **kwargs)
scanner.subprocess.Popen = fake_popen
try:
    scanner._git(Path("."), "ls-files", max_output=100)
except (RuntimeError, ValueError) as exc:
    assert len(str(exc)) < 9000
    print(type(exc).__name__)
"""
    for program, expected in [
        ("sys.exit(1)", "RuntimeError"),
        ("sys.stdout.write('x' * 200000)", "ValueError"),
    ]:
        result = subprocess.run(
            [sys.executable, "-c", script, program],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        assert result.stdout.strip() == expected
