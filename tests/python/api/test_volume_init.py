import os
from pathlib import Path

import pytest
from rag_repo.api.volume_init import (
    _check_data_as_user,
    _read_source_credential,
    copy_credential,
    initialize_data_directory,
    initialize_volumes,
)


@pytest.fixture
def unprivileged_check(monkeypatch):
    for name in ("setgroups", "setgid", "setuid"):
        monkeypatch.setattr(
            f"rag_repo.api.volume_init.os.{name}", lambda *_args: None, raising=False
        )


def test_model_cache_accepts_read_only_files(tmp_path, monkeypatch, unprivileged_check):
    cache = tmp_path / "models"
    cache.mkdir()
    blob = cache / "blob"
    blob.write_bytes(b"model")
    from rag_repo.api import volume_init

    access = volume_init.os.access
    monkeypatch.setattr(
        volume_init.os,
        "access",
        lambda path, mode: False if path == blob and mode & os.W_OK else access(path, mode),
    )
    _check_data_as_user(cache, 1000, 1000, model_cache=True)
    with pytest.raises(PermissionError):
        _check_data_as_user(cache, 1000, 1000)


def test_model_cache_accepts_internal_file_links(tmp_path, unprivileged_check):
    cache = tmp_path / "models"
    cache.mkdir()
    (cache / "blob").write_bytes(b"model")
    try:
        (cache / "snapshot").symlink_to("blob")
    except OSError:
        pytest.skip("Symlinks unavailable")
    _check_data_as_user(cache, 1000, 1000, model_cache=True)
    with pytest.raises(PermissionError):
        _check_data_as_user(cache, 1000, 1000)


@pytest.mark.parametrize("target", ["outside", "missing", "directory"])
def test_model_cache_rejects_unsafe_links(tmp_path, unprivileged_check, target):
    cache = tmp_path / "models"
    cache.mkdir()
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside")
    directory = cache / "directory"
    directory.mkdir()
    destinations = {"outside": outside, "missing": cache / "missing", "directory": directory}
    try:
        (cache / "link").symlink_to(destinations[target], target_is_directory=target == "directory")
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(PermissionError):
        _check_data_as_user(cache, 1000, 1000, model_cache=True)


def test_fresh_data_directory_is_initialized_without_touching_existing_files(
    tmp_path: Path,
    monkeypatch,
):
    monkeypatch.setattr("rag_repo.api.volume_init._chown", lambda *_args: None)
    monkeypatch.setattr(
        "rag_repo.api.volume_init._verify_data_access", lambda *_args: None, raising=False
    )
    data = tmp_path / "data"
    data.mkdir()
    assert initialize_data_directory(data)
    assert data.exists()

    existing = data / "existing-index-file"
    existing.write_bytes(b"preserve-me")
    before = existing.stat()
    assert not initialize_data_directory(data)
    after = existing.stat()
    assert existing.read_bytes() == b"preserve-me"
    assert (before.st_mode, before.st_uid, before.st_gid) == (
        after.st_mode,
        after.st_uid,
        after.st_gid,
    )


def test_initialize_volumes_initializes_data_and_credentials(
    tmp_path: Path,
    monkeypatch,
):
    monkeypatch.setattr("rag_repo.api.volume_init._chown", lambda *_args: None)
    monkeypatch.setattr(
        "rag_repo.api.volume_init._verify_data_access", lambda *_args: None, raising=False
    )
    monkeypatch.setattr("rag_repo.api.volume_init.initialize_credentials", lambda *_args: True)
    api = tmp_path / "api-secrets"
    app = tmp_path / "app-secrets"
    data = tmp_path / "data"
    models = tmp_path / "models"
    api.mkdir()
    app.mkdir()

    result = initialize_volumes(
        data_dir=data,
        models_dir=models,
        api_secret_dir=api,
        app_secret_dir=app,
    )

    assert result["api_credentials_initialized"]
    assert result["app_credentials_initialized"]


def test_copy_credential_rejects_missing_empty_and_symlink_sources(
    tmp_path: Path,
    monkeypatch,
):
    monkeypatch.setattr("rag_repo.api.volume_init._chown", lambda *_args: None)
    monkeypatch.setattr(
        "rag_repo.api.volume_init._read_source_credential", lambda p: p.read_bytes(), raising=False
    )
    destination = tmp_path / "destination" / "credential"

    with pytest.raises(PermissionError, match="missing"):
        copy_credential(tmp_path / "missing", destination)

    empty = tmp_path / "empty"
    empty.write_bytes(b"")
    with pytest.raises(PermissionError, match="empty"):
        copy_credential(empty, destination)

    target = tmp_path / "target"
    target.write_bytes(b"synthetic")
    symlink = tmp_path / "credential-link"
    try:
        symlink.symlink_to(target)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(PermissionError):
        copy_credential(symlink, destination)


def test_existing_volume_access_failure_is_actionable_and_non_destructive(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    marker = data / "index"
    marker.write_bytes(b"preserve")
    before = (data.stat(), marker.stat())

    def denied(*_args):
        raise PermissionError("UID/GID 1000 cannot access existing volume; migrate explicitly")

    monkeypatch.setattr("rag_repo.api.volume_init._verify_data_access", denied, raising=False)
    with pytest.raises(PermissionError, match="migrate explicitly"):
        initialize_data_directory(data)
    assert (data.stat(), marker.stat()) == before
    assert marker.read_bytes() == b"preserve"


def test_insecure_source_is_rejected_before_destination_mutation(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.write_bytes(b"synthetic")
    destination = tmp_path / "destination"
    destination.write_bytes(b"previous")

    def denied(_path):
        raise PermissionError("Source permissions cannot be verified")

    monkeypatch.setattr("rag_repo.api.volume_init._read_source_credential", denied, raising=False)
    with pytest.raises(PermissionError, match="cannot be verified"):
        copy_credential(source, destination)
    assert destination.read_bytes() == b"previous"


@pytest.mark.parametrize("filesystem", ["9p", "virtiofs", "fuse", "cifs", ""])
def test_translated_or_unverifiable_source_filesystem_fails_closed(
    tmp_path, monkeypatch, filesystem
):
    monkeypatch.setattr("rag_repo.api.volume_init.sys.platform", "linux")
    monkeypatch.setattr("rag_repo.api.volume_init._source_filesystem", lambda _p: filesystem)
    with pytest.raises(PermissionError, match="cannot be verified"):
        _read_source_credential(tmp_path / "credential")


def test_non_linux_source_verification_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr("rag_repo.api.volume_init.sys.platform", "win32")
    with pytest.raises(PermissionError, match="cannot be verified outside Linux"):
        _read_source_credential(tmp_path / "credential")


def test_mermaid_initializer_preserves_unknown_content(tmp_path):
    from rag_repo.api import volume_init

    directory = tmp_path / "mermaid"
    directory.mkdir()
    marker = directory / "renderer.sock"
    marker.write_bytes(b"never remove an unexpected regular file")
    before = (directory.stat(), marker.stat())
    with pytest.raises(PermissionError):
        volume_init.initialize_mermaid_directory(directory)
    assert marker.read_bytes() == b"never remove an unexpected regular file"
    assert (directory.stat(), marker.stat()) == before


def test_mermaid_initializer_requires_linux_before_mutation(tmp_path, monkeypatch):
    from rag_repo.api import volume_init

    monkeypatch.setattr(volume_init.sys, "platform", "win32")
    directory = tmp_path / "missing"
    with pytest.raises(PermissionError, match="Linux"):
        volume_init.initialize_mermaid_directory(directory)
    assert not directory.exists()
