import os
import subprocess
import sys
from pathlib import Path

import pytest
from rag_repo.core import scanner
from rag_repo.core.scanner import index_is_current, repository_state, scan_repository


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
        "--index-url https://synthetic-ci-user:synthetic-password@packages.example/simple",
        "package @ git+https://synthetic-token@packages.example/project.git",
        "package @ https://packages.example/package.whl?access_token=synthetic-token",
        "package @ https://packages.example/package.whl?private_token=synthetic-token",
        "package @ https://packages.example/package.whl?secret_key=synthetic-token",
        "package @ https://packages.example/package.whl?auth_token=synthetic-token",
        "package @ https://packages.example/package.whl?session_token=synthetic-token",
        "package @ https://packages.example/package.whl?%74oken=synthetic-token",
        "package @ https://packages.example/package.whl?key=synthetic-key-1234",
        "package @ https://packages.example/package.whl?X-Goog-Signature=synthetic-signature",
        "package @ https://packages.example/package.whl?%58-Goog-Signature=synthetic-signature",
        "package @ https://packages.example/package.whl?oauth_token=synthetic-token",
        "package @ https://packages.example/package.whl?id_token=synthetic-token",
        "package @ https://packages.example/package.whl?refresh_token=synthetic-token",
    ],
)
def test_requirements_txt_with_url_credentials_is_skipped(repository, requirement):
    (repository / "requirements.txt").write_text(requirement + "\n", encoding="utf-8")

    result = scan_repository(repository)

    assert "requirements.txt" not in {file.path for file in result.files}
    assert "requirements.txt: suspected secret" in result.skipped
    assert requirement not in "\n".join(result.skipped)


def test_requirements_url_userinfo_values_are_filtered_across_files(repository):
    username = "synthetic-user-token-123"
    encoded_username = "synthetic%2Duser%2Dtoken%2D123"
    password = "synthetic-password-token-456"
    (repository / "requirements.txt").write_text(
        "package @ https://"
        + encoded_username
        + ":"
        + password
        + "@packages.example/project.whl\n",
        encoding="utf-8",
    )
    (repository / "username.md").write_text(username, encoding="utf-8")
    (repository / "encoded.md").write_text(encoded_username, encoding="utf-8")
    (repository / "password.md").write_text(password, encoding="utf-8")

    result = scan_repository(repository)

    indexed_paths = {file.path for file in result.files}
    assert not indexed_paths.intersection(
        {"requirements.txt", "username.md", "encoded.md", "password.md"}
    )
    assert all(
        value not in "\n".join(file.path + file.text for file in result.files)
        for value in (username, encoded_username, password)
    )
    assert all(
        value not in "\n".join(result.skipped) for value in (username, encoded_username, password)
    )


@pytest.mark.parametrize("parameter", ["token", "auth_token", "secret_key", "session_token", "key"])
def test_requirements_short_credential_values_fail_closed(repository, parameter):
    (repository / "requirements.txt").write_text(
        f"package @ https://packages.example/project.whl?{parameter}=short\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="too short for safe filtering"):
        scan_repository(repository)


def test_requirements_short_url_password_fails_closed(repository):
    (repository / "requirements.txt").write_text(
        "package @ https://synthetic-user:tiny@packages.example/project.whl\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="too short for safe filtering"):
        scan_repository(repository)


def test_requirements_short_username_only_userinfo_fails_closed(repository):
    (repository / "requirements.txt").write_text(
        "package @ https://x@packages.example/project.whl\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="too short for safe filtering"):
        scan_repository(repository)


def test_requirements_short_username_with_long_password_fails_closed(repository):
    (repository / "requirements.txt").write_text(
        "package @ https://x:synthetic-password-token@packages.example/project.whl\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="too short for safe filtering"):
        scan_repository(repository)


def test_quoted_encoded_query_credential_is_filtered_across_files(repository):
    encoded_value = "synthetic%2Dtoken%2D1234"
    decoded_value = "synthetic-token-1234"
    (repository / "requirements.txt").write_text(
        'package @ "https://packages.example/project.whl?auth_token=' + encoded_value + '"\n',
        encoding="utf-8",
    )
    (repository / "decoded.md").write_text(decoded_value, encoding="utf-8")
    (repository / "encoded.md").write_text(encoded_value, encoding="utf-8")

    result = scan_repository(repository)

    indexed_paths = {file.path for file in result.files}
    assert not indexed_paths.intersection({"requirements.txt", "decoded.md", "encoded.md"})
    assert all(
        value not in "\n".join(file.path + file.text for file in result.files)
        for value in (encoded_value, decoded_value)
    )
    assert all(value not in "\n".join(result.skipped) for value in (encoded_value, decoded_value))


def test_quoted_short_query_credential_fails_closed(repository):
    (repository / "requirements.txt").write_text(
        'package @ "https://packages.example/project.whl?token=short"\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="too short for safe filtering"):
        scan_repository(repository)


def test_requirements_txt_with_nonsecret_query_parameter_remains_indexable(repository):
    requirement = "package @ https://packages.example/package.whl?download=1"
    (repository / "requirements.txt").write_text(requirement + "\n", encoding="utf-8")

    result = scan_repository(repository)

    requirements_file = next(file for file in result.files if file.path == "requirements.txt")
    assert requirement in requirements_file.text
    assert "requirements.txt: suspected secret" not in result.skipped


@pytest.mark.parametrize(
    "content",
    [
        "-----BEGIN PRIVATE KEY-----\nfixture\n",
        "AKIA" + "A" * 16,
        "ghp_" + "A" * 36,
        "github_pat_" + "A" * 22,
        "glpat-" + "A" * 20,
        "hf_" + "A" * 20,
        "sk-" + "A" * 20,
        'api_key = "synthetic-value-1234"',
        '{"password": "synthetic-value-1234"}',
        'client_secret = "synthetic-client-secret-1234"',
        '{"refresh_token": "synthetic-refresh-token-1234"}',
        'AWS_SECRET_ACCESS_KEY = "synthetic-aws-secret-access-key-1234"',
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


@pytest.mark.parametrize(
    "content",
    [
        "client_secret: synthetic-client-secret-1234\n",
        "refresh_token: synthetic-refresh-token-1234\n",
        "api_key: " + ("abcdef0123456789" * 2) + "\n",
        "api_key: " + ("g" * 24) + ("2" * 16) + "\n",
    ],
)
def test_unquoted_secret_values_skip_supported_files(repository, content):
    (repository / "settings.yaml").write_text(content, encoding="utf-8")

    result = scan_repository(repository)

    assert "settings.yaml" not in {file.path for file in result.files}
    assert "settings.yaml: suspected secret" in result.skipped
    assert content.strip() not in "\n".join(result.skipped)


def test_unquoted_placeholder_remains_indexable(repository):
    (repository / "settings.yaml").write_text(
        "client_secret: change-me-before-use\n", encoding="utf-8"
    )

    assert "settings.yaml" in {file.path for file in scan_repository(repository).files}


def test_secret_value_in_filename_is_redacted_from_skip_report(repository):
    value = "synthetic-value-1234"
    (repository / f"{value}.py").write_text(f'api_key = "{value}"', encoding="utf-8")
    (repository / f"{value}.md").write_bytes(b"binary\0")
    result = scan_repository(repository)
    assert "[redacted].py: suspected secret" in result.skipped
    assert "[redacted].md: binary content" in result.skipped
    assert value not in "\n".join(result.skipped)


def test_format_control_in_filename_is_not_indexed_or_reported(repository):
    filename = "source\u202eexe.md"
    (repository / filename).write_text("misleading filename", encoding="utf-8")

    result = scan_repository(repository)

    assert filename not in {file.path for file in result.files}
    assert "[redacted]: invalid filename characters" in result.skipped
    assert filename not in "\n".join(result.skipped)


def test_secret_from_one_file_excludes_other_files_with_value_in_path(repository):
    value = "synthetic-value-1234"
    (repository / "credentials.py").write_text(f'api_key = "{value}"\n', encoding="utf-8")
    (repository / f"notes-{value}.md").write_text(
        "Harmless text stored under a secret-bearing name.\n", encoding="utf-8"
    )

    result = scan_repository(repository)

    assert "notes-" + value + ".md" not in {file.path for file in result.files}
    assert all(value not in file.path for file in result.files)
    assert value not in "\n".join(result.skipped)
    assert "notes-[redacted].md: contains suspected secret value" in "\n".join(result.skipped)


def test_secret_from_one_file_excludes_other_files_with_value_in_content(repository):
    value = "synthetic-value-1234"
    (repository / "credentials.py").write_text(f'api_key = "{value}"\n', encoding="utf-8")
    (repository / "notes.md").write_text(
        f"This text repeats the value: {value}\n", encoding="utf-8"
    )

    result = scan_repository(repository)

    assert "notes.md" not in {file.path for file in result.files}
    assert value not in "\n".join(file.text for file in result.files)
    assert value not in "\n".join(result.skipped)
    assert "notes.md: contains suspected secret value" in result.skipped


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("credentials.py", b'api_key = "synthetic-value-1234"\n'),
        ("binary.md", b"\0binary"),
    ],
)
def test_scan_byte_limit_counts_content_skipped_later(repository, monkeypatch, name, content):
    (repository / "README.md").unlink()
    (repository / "module.cs").unlink()
    (repository / name).write_bytes(content)
    monkeypatch.setattr("rag_repo.core.scanner.MAX_SCANNED_BYTES", 1)

    with pytest.raises(ValueError, match="scanned bytes"):
        scan_repository(repository)


def test_scan_byte_limit_counts_bytes_read_from_secret_files(repository, monkeypatch):
    (repository / "README.md").unlink()
    (repository / "module.cs").unlink()
    first = b'api_key = "synthetic-value-1234"\n'
    second = b'api_key = "another-synthetic-value-5678"\n'
    (repository / "a-secret.py").write_bytes(first)
    (repository / "z-secret.py").write_bytes(second)
    monkeypatch.setattr("rag_repo.core.scanner.MAX_SCANNED_BYTES", len(first) + len(second) - 1)

    with pytest.raises(ValueError, match="scanned bytes"):
        scan_repository(repository)


def test_scanner_uses_unbuffered_reads_and_rejects_growth_during_read(repository, monkeypatch):
    import rag_repo.core.scanner as scanner

    initial_sizes = {
        "README.md": (repository / "README.md").stat().st_size,
        "module.cs": (repository / "module.cs").stat().st_size,
    }
    monkeypatch.setattr("rag_repo.core.scanner.MAX_SCANNED_BYTES", sum(initial_sizes.values()))
    real_fdopen = os.fdopen
    real_fstat = os.fstat
    buffering_values = []
    fstat_counts = {}

    def track_fdopen(descriptor, mode, buffering=-1):
        buffering_values.append(buffering)
        return real_fdopen(descriptor, mode, buffering=buffering)

    def report_growth(descriptor):
        file_stat = real_fstat(descriptor)
        identity = (file_stat.st_dev, file_stat.st_ino)
        fstat_counts[identity] = fstat_counts.get(identity, 0) + 1
        if fstat_counts[identity] == 2:
            values = list(file_stat)
            values[6] += 1
            return os.stat_result(values)
        return file_stat

    monkeypatch.setattr(scanner.os, "fdopen", track_fdopen)
    monkeypatch.setattr(scanner.os, "fstat", report_growth)

    result = scan_repository(repository)

    assert buffering_values == [0, 0]
    assert not result.files
    assert "README.md: file changed while reading" in result.skipped
    assert "module.cs: file changed while reading" in result.skipped


def test_scanner_completes_bounded_reads_when_unbuffered_read_is_short(repository, monkeypatch):
    import rag_repo.core.scanner as scanner

    real_fdopen = os.fdopen
    requested_sizes = []

    class ShortReader:
        def __init__(self, source):
            self.source = source

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            self.source.close()

        def fileno(self):
            return self.source.fileno()

        def read(self, size):
            requested_sizes.append(size)
            return self.source.read(min(size, 5))

    def short_fdopen(descriptor, mode, buffering=-1):
        assert buffering == 0
        return ShortReader(real_fdopen(descriptor, mode, buffering=buffering))

    monkeypatch.setattr(scanner.os, "fdopen", short_fdopen)

    result = scan_repository(repository)

    assert {file.path for file in result.files} == {"README.md", "module.cs"}
    assert len(requested_sizes) > 2
    assert all(size > 0 for size in requested_sizes)


def test_secret_like_filename_is_skipped_even_with_safe_contents(repository):
    value = "synthetic-value-1234"
    filename = f"api_key={value}.yaml"
    (repository / filename).write_text("This file contains harmless text.\n", encoding="utf-8")

    result = scan_repository(repository)

    assert filename not in {file.path for file in result.files}
    assert any("[redacted].yaml: suspected secret" in item for item in result.skipped)
    assert value not in "\n".join(result.skipped)


def test_secret_value_limit_fails_closed_across_files(repository, monkeypatch):
    monkeypatch.setattr("rag_repo.core.scanner.MAX_SUSPECTED_SECRET_VALUES", 1)
    (repository / "credentials.py").write_text(
        'api_key = "synthetic-value-1234"\npassword = "synthetic-value-5678"\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="too many suspected secrets"):
        scan_repository(repository)


def test_repeated_secret_matches_do_not_hide_a_later_distinct_value(repository, monkeypatch):
    first = "synthetic-value-1234"
    later = "another-synthetic-value-5678"
    repeated = f'api_key = "{first}"\n' * 101
    (repository / "credentials.py").write_text(
        repeated + f'api_key = "{later}"\n', encoding="utf-8"
    )
    (repository / f"notes-{later}.md").write_text("Harmless text.\n", encoding="utf-8")
    monkeypatch.setattr("rag_repo.core.scanner.MAX_SUSPECTED_SECRET_VALUES", 1)

    with pytest.raises(ValueError, match="too many suspected secrets"):
        scan_repository(repository)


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


def test_outside_hard_link_is_not_read(repository, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("private outside content", encoding="utf-8")
    linked = repository / "linked.md"
    try:
        os.link(outside, linked)
    except OSError as exc:
        pytest.skip(f"Hard-link creation unavailable: {exc}")

    result = scan_repository(repository)

    assert "linked.md" not in {file.path for file in result.files}
    assert any("linked.md: multiple hard links" in item for item in result.skipped)
    assert "private outside content" not in "\n".join(source.text for source in result.files)


def test_hard_link_substitution_is_rejected_before_read(repository, tmp_path, monkeypatch):
    outside = tmp_path / "outside.md"
    outside.write_text("private outside content", encoding="utf-8")
    outside_info = outside.stat()
    target = repository / "race.md"
    target.write_text("initial repository content", encoding="utf-8")
    moved_target = repository / "race-original.md"
    real_open_source_file = scanner._open_source_file
    real_fdopen = os.fdopen
    outside_read = False
    replaced = False

    class ReadProbe:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def fileno(self):
            return self.stream.fileno()

        def read(self, size=-1):
            nonlocal outside_read
            outside_read = True
            return self.stream.read(size)

    def substitute_hard_link(root, relative):
        nonlocal replaced
        if relative == Path("race.md") and not replaced:
            (root / relative).rename(moved_target)
            try:
                os.link(outside, root / relative)
            except OSError as exc:
                moved_target.rename(root / relative)
                pytest.skip(f"Hard-link creation unavailable: {exc}")
            replaced = True
        return real_open_source_file(root, relative)

    def track_outside_reads(descriptor, *args, **kwargs):
        opened = os.fstat(descriptor)
        stream = real_fdopen(descriptor, *args, **kwargs)
        if (opened.st_dev, opened.st_ino) == (outside_info.st_dev, outside_info.st_ino):
            return ReadProbe(stream)
        return stream

    monkeypatch.setattr(scanner, "_open_source_file", substitute_hard_link)
    monkeypatch.setattr(scanner.os, "fdopen", track_outside_reads)
    try:
        with pytest.raises(RuntimeError, match="Repository changed while scanning"):
            scan_repository(repository)
    finally:
        if replaced:
            target.unlink()
            moved_target.rename(target)

    assert replaced
    assert not outside_read


@pytest.mark.skipif(os.name == "nt", reason="POSIX descriptor-relative traversal test")
def test_open_source_file_stays_anchored_when_parent_is_replaced(repository, tmp_path, monkeypatch):
    directory = repository / "nested"
    directory.mkdir()
    source = directory / "source.md"
    source.write_text("repository content", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "source.md").write_text("outside content", encoding="utf-8")
    moved_directory = repository / "nested-original"
    real_open = os.open
    swapped = False

    def replace_parent_before_open(path, flags, *args, **kwargs):
        nonlocal swapped
        if path == "source.md" and kwargs.get("dir_fd") is not None and not swapped:
            directory.rename(moved_directory)
            directory.symlink_to(outside, target_is_directory=True)
            swapped = True
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(scanner.os, "open", replace_parent_before_open)
    monkeypatch.setattr(
        scanner.os, "supports_dir_fd", os.supports_dir_fd | {replace_parent_before_open}
    )
    try:
        descriptor = scanner._open_source_file(repository, Path("nested/source.md"))
        try:
            content = os.read(descriptor, 100).decode("utf-8")
        finally:
            os.close(descriptor)
        assert swapped
        assert content == "repository content"
    finally:
        if directory.is_symlink():
            directory.unlink()
        moved_directory.rename(directory)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction race test")
def test_open_source_file_rejects_parent_junction_race(repository, tmp_path, monkeypatch):
    directory = repository / "nested"
    directory.mkdir()
    source = directory / "source.md"
    source.write_text("repository content", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "source.md").write_text("outside content", encoding="utf-8")
    moved_directory = repository / "nested-original"
    real_open = os.open
    swapped = False

    def replace_parent_before_open(path, flags, *args, **kwargs):
        nonlocal swapped
        if Path(path) == source and not swapped:
            directory.rename(moved_directory)
            result = subprocess.run(
                ["cmd.exe", "/c", "mklink", "/J", str(directory), str(outside)],
                capture_output=True,
                text=True,
            )
            if result.returncode:
                detail = result.stderr or result.stdout
                pytest.skip(f"Could not create a temporary junction: {detail}")
            swapped = True
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(scanner.os, "open", replace_parent_before_open)
    try:
        with pytest.raises(OSError, match="reparse point"):
            scanner._open_source_file(repository, Path("nested/source.md"))
        assert swapped
    finally:
        if swapped:
            directory.rmdir()
        moved_directory.rename(directory)


@pytest.mark.skipif(os.name != "nt", reason="Windows junction test")
def test_repository_root_junction_is_rejected(tmp_path):
    target = tmp_path / "target-repository"
    target.mkdir()
    subprocess.run(["git", "init", "-q", str(target)], check=True)
    (target / "README.md").write_text("outside target", encoding="utf-8")
    junction = tmp_path / "repository-junction"
    result = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(junction), str(target)],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        pytest.skip(f"Could not create a temporary junction: {result.stderr or result.stdout}")
    try:
        with pytest.raises(ValueError, match="reparse points"):
            scan_repository(junction)
    finally:
        junction.rmdir()


@pytest.mark.skipif(os.name != "nt", reason="Windows junction test")
def test_repository_file_junction_is_not_read(repository, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "linked.md").write_text("junction target must not be indexed", encoding="utf-8")
    junction = repository / "linked"
    result = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        pytest.skip(f"Could not create a temporary junction: {result.stderr or result.stdout}")
    try:
        git_add = subprocess.run(
            ["git", "-C", str(repository), "add", "linked/linked.md"],
            capture_output=True,
            text=True,
        )
        if git_add.returncode:
            pytest.skip(f"Git could not enumerate a junction child: {git_add.stderr}")
        result = scan_repository(repository)
        assert "linked/linked.md" not in {file.path for file in result.files}
        assert any("reparse point" in item for item in result.skipped)
    finally:
        junction.rmdir()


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
    monkeypatch.setattr("rag_repo.core.scanner.MAX_REPOSITORY_FILES", 1)
    with pytest.raises(ValueError, match="candidate files"):
        scan_repository(repository)
    monkeypatch.setattr("rag_repo.core.scanner.MAX_REPOSITORY_FILES", 100)
    monkeypatch.setattr("rag_repo.core.scanner.MAX_SCANNED_BYTES", 1)
    with pytest.raises(ValueError, match="scanned bytes"):
        scan_repository(repository)


def test_git_listing_limits_include_unsupported_paths(repository, monkeypatch):
    (repository / "unindexed.bin").write_bytes(b"x")
    monkeypatch.setattr("rag_repo.core.scanner.MAX_GIT_LIST_BYTES", 1)
    with pytest.raises(ValueError, match="listing exceeds .* bytes"):
        repository_state(repository)
    monkeypatch.setattr("rag_repo.core.scanner.MAX_GIT_LIST_BYTES", 100_000)
    monkeypatch.setattr("rag_repo.core.scanner.MAX_GIT_LIST_PATHS", 1)
    with pytest.raises(ValueError, match="listing exceeds .* paths"):
        repository_state(repository)


def test_git_listing_drains_large_stderr_without_hanging(tmp_path):
    script = """
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "packages" / "python" / "src"))
import rag_repo.core.scanner as scanner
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
            cwd=Path(__file__).resolve().parents[3],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        assert result.stdout.strip() == expected


@pytest.mark.parametrize("bounded", [False, True])
def test_git_does_not_inherit_open_protocol_stdin(bounded):
    script = """
import subprocess
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "packages" / "python" / "src"))
import rag_repo.core.scanner as scanner
real_popen = subprocess.Popen
def fake_popen(command, **kwargs):
    code = "import sys; sys.stdin.read(); sys.stdout.write('ok')"
    return real_popen([sys.executable, "-c", code], **kwargs)
scanner.subprocess.Popen = fake_popen
kwargs = {"max_output": 100} if sys.argv[1] == "bounded" else {}
assert scanner._git(Path("."), "rev-parse", **kwargs) == b"ok"
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, "bounded" if bounded else "unbounded"],
        cwd=Path(__file__).resolve().parents[3],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        assert process.stdin is not None
        process.stdin.close()
        process.wait(timeout=5)
        pytest.fail("Git inherited and blocked on the open protocol stdin")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    _, stderr = process.communicate()
    assert process.returncode == 0, stderr.decode("utf-8", "replace")
