from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest
from rag_repo.api.auth import verify_token

import deploy.docker.api.provision_api_credentials as provisioner
from deploy.docker.api.provision_api_credentials import main


def test_add_and_revoke_independent_client(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    capsys.readouterr()

    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "desktop-one",
            "--output-dir",
            str(tmp_path),
        ],
    )
    assert main() == 0
    capsys.readouterr()

    verifier = json.loads((tmp_path / "api_tokens.json").read_text(encoding="ascii"))
    assert len(verifier["verifiers"]) == 2
    token_file = tmp_path / "clients" / "desktop-one.token"
    assert token_file.is_file()
    token = token_file.read_text(encoding="ascii").strip()
    client = json.loads((tmp_path / "client_registry.json").read_text(encoding="ascii"))["clients"][
        "desktop-one"
    ]
    assert client["verifier"] in verifier["verifiers"]
    assert verify_token(token, client["verifier"])

    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--revoke-client",
            "desktop-one",
            "--output-dir",
            str(tmp_path),
        ],
    )
    assert main() == 0
    capsys.readouterr()

    verifier = json.loads((tmp_path / "api_tokens.json").read_text(encoding="ascii"))
    assert len(verifier["verifiers"]) == 1
    assert not token_file.exists()


def test_add_client_rejects_case_insensitive_name_collision(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    capsys.readouterr()

    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "Desktop",
            "--output-dir",
            str(tmp_path),
        ],
    )
    assert main() == 0
    capsys.readouterr()
    registry_path = tmp_path / "client_registry.json"
    verifier_path = tmp_path / "api_tokens.json"
    token_file = tmp_path / "clients" / "Desktop.token"
    original_registry = registry_path.read_text(encoding="ascii")
    original_verifiers = verifier_path.read_text(encoding="ascii")
    original_token = token_file.read_text(encoding="ascii")

    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "desktop",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(PermissionError, match="already exists"):
        main()

    assert registry_path.read_text(encoding="ascii") == original_registry
    assert verifier_path.read_text(encoding="ascii") == original_verifiers
    assert token_file.read_text(encoding="ascii") == original_token


def test_add_client_preserves_unregistered_existing_token_file(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    clients_dir = tmp_path / "clients"
    provisioner.ensure_private_directory(clients_dir)
    orphan = clients_dir / "desktop-orphan.token"
    orphan.write_text("preserve-this-credential\n", encoding="ascii")
    verifier_path = tmp_path / "api_tokens.json"
    registry_path = tmp_path / "client_registry.json"
    original_verifiers = verifier_path.read_bytes()
    original_registry = registry_path.read_bytes()

    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "desktop-orphan",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(PermissionError, match="already exists"):
        main()

    assert orphan.read_text(encoding="ascii") == "preserve-this-credential\n"
    assert verifier_path.read_bytes() == original_verifiers
    assert registry_path.read_bytes() == original_registry


def test_registry_rejects_case_insensitive_name_collisions(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    registry_path = tmp_path / "client_registry.json"
    registry = json.loads(registry_path.read_text(encoding="ascii"))
    registry["clients"]["Desktop"] = {
        "token_file": "clients/Desktop.token",
        "verifier": provisioner.token_verifier("desktop-token"),
    }
    registry["clients"]["desktop"] = {
        "token_file": "clients/desktop.token",
        "verifier": provisioner.token_verifier("another-desktop-token"),
    }
    provisioner.write_private_text(
        registry_path,
        json.dumps(registry, sort_keys=True),
        prefix=".registry.",
    )

    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--list", "--output-dir", str(tmp_path)],
    )
    with pytest.raises(PermissionError, match="unique regardless of case"):
        main()


def test_legacy_registry_verifier_fails_closed_without_rewriting_credentials(
    monkeypatch, tmp_path: Path, capsys
):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    capsys.readouterr()

    legacy_verifier = "a" * 64
    verifiers_path = tmp_path / "api_tokens.json"
    verifier_document = json.loads(verifiers_path.read_text(encoding="ascii"))
    verifier_document["verifiers"].append(legacy_verifier)
    provisioner.write_private_text(
        verifiers_path,
        json.dumps(verifier_document, sort_keys=True),
        prefix=".api_tokens.",
    )
    provisioner.write_registry(
        tmp_path / "client_registry.json",
        {"legacy": legacy_verifier},
    )

    registry_path = tmp_path / "client_registry.json"
    provisioner.write_registry(registry_path, {"legacy": legacy_verifier})
    original_registry = registry_path.read_bytes()
    original_verifiers = verifiers_path.read_bytes()

    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--revoke-client",
            "legacy",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(PermissionError, match="(?i)legacy.*reprovision"):
        main()
    assert registry_path.read_bytes() == original_registry
    assert verifiers_path.read_bytes() == original_verifiers


def test_legacy_api_verifier_fails_closed_without_rewriting_credentials(
    monkeypatch, tmp_path: Path
):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    verifier_path = tmp_path / "api_tokens.json"
    document = json.loads(verifier_path.read_text(encoding="ascii"))
    document["verifiers"].append("b" * 64)
    provisioner.write_private_text(
        verifier_path,
        json.dumps(document, sort_keys=True),
        prefix=".api_tokens.",
    )
    original_verifiers = verifier_path.read_bytes()
    registry_path = tmp_path / "client_registry.json"
    original_registry = registry_path.read_bytes()

    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "desktop",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(PermissionError, match="(?i)legacy.*reprovision"):
        main()
    assert verifier_path.read_bytes() == original_verifiers
    assert registry_path.read_bytes() == original_registry


@pytest.mark.parametrize("registry_present", [False, True])
def test_replace_rejects_legacy_verifier_without_overwriting_credentials(
    monkeypatch, tmp_path: Path, registry_present
):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    registry_path = tmp_path / "client_registry.json"
    if not registry_present:
        registry_path.unlink()
    original_registry = registry_path.read_bytes() if registry_present else None
    verifier_path = tmp_path / "api_tokens.json"
    provisioner.write_private_text(
        verifier_path,
        json.dumps({"verifiers": ["a" * 64]}),
        prefix=".api_tokens.",
    )
    token_path = tmp_path / "streamlit_api_token"
    original_verifiers = verifier_path.read_bytes()
    original_token = token_path.read_bytes()

    with pytest.raises(PermissionError, match="(?i)legacy.*reprovision"):
        main()

    assert verifier_path.read_bytes() == original_verifiers
    assert token_path.read_bytes() == original_token
    assert (registry_path.read_bytes() if registry_present else None) == original_registry
    assert registry_path.exists() == registry_present


def test_revoke_named_client_without_token_file_still_removes_verifier(
    monkeypatch,
    tmp_path: Path,
):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "desktop-missing",
            "--output-dir",
            str(tmp_path),
        ],
    )
    assert main() == 0
    token_file = tmp_path / "clients" / "desktop-missing.token"
    token_file.unlink()

    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--revoke-client",
            "desktop-missing",
            "--output-dir",
            str(tmp_path),
        ],
    )
    assert main() == 0
    verifier = json.loads((tmp_path / "api_tokens.json").read_text(encoding="ascii"))
    assert len(verifier["verifiers"]) == 1


def test_add_client_rolls_back_if_verifier_write_fails(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    verifier_path = tmp_path / "api_tokens.json"
    registry_path = tmp_path / "client_registry.json"
    original_verifiers = verifier_path.read_text(encoding="ascii")
    original_registry = json.loads(registry_path.read_text(encoding="ascii"))
    write_private_text = provisioner.write_private_text
    fail_once = True

    def fail_verifier_once(path, text, *, prefix):
        nonlocal fail_once
        if Path(path).name == "api_tokens.json" and fail_once:
            fail_once = False
            raise OSError("synthetic verifier write failure")
        return write_private_text(path, text, prefix=prefix)

    monkeypatch.setattr(provisioner, "write_private_text", fail_verifier_once)
    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "desktop-rollback",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(OSError, match="synthetic verifier write failure"):
        main()

    assert verifier_path.read_text(encoding="ascii") == original_verifiers
    assert json.loads(registry_path.read_text(encoding="ascii")) == original_registry
    assert not (tmp_path / "clients" / "desktop-rollback.token").exists()


def test_rejects_reserved_streamlit_client_name(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "streamlit",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(PermissionError, match="reserved"):
        main()


def test_rejects_registry_traversal(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    (tmp_path / "client_registry.json").write_text(
        json.dumps(
            {
                "clients": {
                    "desktop": {
                        "token_file": "../outside.token",
                        "verifier": provisioner.token_verifier("desktop-token"),
                    }
                }
            }
        ),
        encoding="ascii",
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--revoke-client",
            "desktop",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(PermissionError, match="unsafe"):
        main()


def test_replace_preserves_named_client(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "desktop",
            "--output-dir",
            str(tmp_path),
        ],
    )
    assert main() == 0
    before = json.loads((tmp_path / "api_tokens.json").read_text(encoding="ascii"))
    assert len(before["verifiers"]) == 2

    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    after = json.loads((tmp_path / "api_tokens.json").read_text(encoding="ascii"))
    assert len(after["verifiers"]) == 2
    assert (tmp_path / "clients" / "desktop.token").is_file()
    client = json.loads((tmp_path / "client_registry.json").read_text(encoding="ascii"))["clients"][
        "desktop"
    ]
    assert client["verifier"] in after["verifiers"]


def test_rejects_dangling_registry_symlink(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    tmp_path.mkdir(exist_ok=True)
    try:
        (tmp_path / "client_registry.json").symlink_to(tmp_path / "missing.json")
    except (NotImplementedError, OSError) as exc:
        pytest.skip(f"Symlink creation is unavailable: {exc}")
    with pytest.raises(PermissionError, match="symbolic links or junctions"):
        main()


@pytest.mark.skipif(os.name != "nt", reason="Windows junction test")
def test_rejects_output_directory_junction(monkeypatch, tmp_path: Path):
    target = tmp_path / "target"
    target.mkdir()
    junction = tmp_path / "secrets"
    result = subprocess.run(
        ["cmd.exe", "/c", "mklink", "/J", str(junction), str(target)],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        pytest.skip(f"Could not create a temporary junction: {result.stderr or result.stdout}")
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(junction)],
    )
    try:
        with pytest.raises(PermissionError, match="symbolic links or junctions"):
            main()
    finally:
        junction.rmdir()


def test_list_excludes_reserved_streamlit(monkeypatch, tmp_path: Path, capsys):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    capsys.readouterr()
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--list", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    assert capsys.readouterr().out.strip() == ""


def test_rejects_malformed_verifier_document(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(
        "sys.argv",
        ["provision_api_credentials.py", "--replace", "--output-dir", str(tmp_path)],
    )
    assert main() == 0
    (tmp_path / "api_tokens.json").write_text(
        json.dumps({"verifiers": "not-a-list"}),
        encoding="ascii",
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "provision_api_credentials.py",
            "--add-client",
            "desktop",
            "--output-dir",
            str(tmp_path),
        ],
    )
    with pytest.raises(PermissionError, match="invalid"):
        main()
