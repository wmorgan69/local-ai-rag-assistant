import os
import subprocess
from pathlib import Path

import pytest
from rag_repo.api.auth import (
    generate_token,
    load_client_verifiers,
    load_restricted_token_file,
    token_verifier,
    validate_private_file,
    write_restricted_token_file,
    write_verifier_file,
)


def test_direct_client_verifiers_accept_generated_tokens():
    first, second = generate_token(), generate_token()
    assert load_client_verifiers(None, f"{first}, {second}") == {
        token_verifier(first),
        token_verifier(second),
    }


@pytest.mark.parametrize("invalid", ["short", "a" * 42, "a" * 43, "!" * 43])
def test_direct_client_verifiers_reject_invalid_token_format(invalid):
    with pytest.raises(PermissionError, match="API credential configuration is invalid"):
        load_client_verifiers(None, f"{generate_token()},{invalid}")


def test_restricted_token_writer_rejects_final_symlink(tmp_path: Path):
    target = tmp_path / "target"
    target.write_text("unchanged\n", encoding="ascii")
    secret = tmp_path / "client.token"
    try:
        secret.symlink_to(target)
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Symlink creation is unavailable: {exc}")

    with pytest.raises(PermissionError, match="symbolic links or junctions"):
        write_restricted_token_file(secret, "replacement")

    assert target.read_text(encoding="ascii") == "unchanged\n"


def test_token_writer_restricts_and_reads_a_local_credential(tmp_path: Path):
    secret = tmp_path / "credentials" / "client.token"
    write_restricted_token_file(secret, "synthetic-token")

    validate_private_file(secret)
    assert load_restricted_token_file(secret) == "synthetic-token"
    if os.name == "posix":
        assert secret.stat().st_mode & 0o077 == 0
        assert secret.parent.stat().st_mode & 0o077 == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows junction test")
def test_restricted_token_writer_rejects_junction_parent(tmp_path: Path):
    target = tmp_path / "target"
    target.mkdir()
    target_secret = target / "client.token"
    write_restricted_token_file(target_secret, "synthetic-token")
    junction = tmp_path / "secrets"
    result = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(junction), str(target)],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        pytest.skip(f"Could not create a temporary junction: {result.stderr or result.stdout}")
    try:
        with pytest.raises(PermissionError, match="symbolic links or junctions"):
            write_restricted_token_file(junction / "client.token", "synthetic-token")
        with pytest.raises(PermissionError, match="symbolic links or junctions"):
            load_restricted_token_file(junction / "client.token")
    finally:
        junction.rmdir()


@pytest.mark.skipif(os.name != "nt", reason="Windows owner SID test")
def test_token_loader_rejects_another_file_owner(tmp_path: Path, monkeypatch):
    secret = tmp_path / "client.token"
    write_restricted_token_file(secret, "synthetic-token")
    monkeypatch.setattr("rag_repo.api.auth._windows_owner_sid", lambda _path: "S-1-5-21-99")

    with pytest.raises(PermissionError, match="owned by the current identity"):
        load_restricted_token_file(secret)


def test_client_verifier_rejects_non_hex_value(tmp_path: Path):
    config = tmp_path / "api_tokens.json"
    write_verifier_file(config, [])
    config.write_text(
        '{"verifiers":["' + ("Z" * 64) + '"]}',
        encoding="ascii",
    )
    with pytest.raises(PermissionError, match="invalid"):
        load_client_verifiers(str(config))


def test_client_verifier_rejects_top_level_list(tmp_path: Path):
    config = tmp_path / "api_tokens.json"
    write_verifier_file(config, [])
    config.write_text('["' + ("a" * 64) + '"]', encoding="ascii")
    with pytest.raises(PermissionError, match="invalid"):
        load_client_verifiers(str(config))


def test_client_verifier_rejects_duplicate_key(tmp_path: Path):
    config = tmp_path / "api_tokens.json"
    write_verifier_file(config, [])
    config.write_text(
        '{"verifiers":[],"verifiers":[]}',
        encoding="ascii",
    )
    with pytest.raises(PermissionError, match="invalid"):
        load_client_verifiers(str(config))


def test_client_verifier_rejects_unrestricted_file_permissions(tmp_path: Path):
    config = tmp_path / "api_tokens.json"
    config.write_text('{"verifiers":[]}', encoding="ascii")

    with pytest.raises(PermissionError, match="owner"):
        load_client_verifiers(str(config))
