import json
import os
import stat

import pytest
from rag_repo.api import volume_init
from rag_repo.api.auth import token_verifier, verify_token


@pytest.fixture
def volumes(tmp_path, monkeypatch):
    api, app = tmp_path / "api", tmp_path / "app"
    api.mkdir()
    app.mkdir()
    if os.name != "posix":
        monkeypatch.setattr(volume_init, "_check_volume_security", lambda *args: None)
        monkeypatch.setattr(volume_init, "_chown", lambda *args: None)
    return api, app


def initialize(volumes):
    api, app = volumes
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    return volume_init.initialize_credentials(api, app, uid, gid)


def test_desktop_token_is_independent_and_added_non_destructively(volumes, monkeypatch, tmp_path):
    api, app = volumes
    desktop = tmp_path / "desktop"
    combined = tmp_path / "combined"
    desktop.mkdir()
    combined.mkdir()

    streamlit_token = "streamlit-synthetic-token-1234567890"
    desktop_token = "avalonia-synthetic-token-1234567890"
    tokens = iter([streamlit_token, desktop_token])
    monkeypatch.setattr(volume_init, "generate_token", lambda: next(tokens))
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000

    assert volume_init.initialize_credentials(api, app, uid, gid)
    verifier_path = api / "api_tokens.json"
    streamlit_path = app / "streamlit_api_token"
    desktop_path = desktop / "avalonia_api_token"
    before = verifier_path.read_bytes()
    assert volume_init.initialize_desktop_credentials(api, app, combined, desktop, uid, gid)
    assert verifier_path.read_bytes() == before
    document = json.loads((combined / "api_tokens.json").read_text(encoding="ascii"))
    verifiers = document["verifiers"]

    assert len(verifiers) == 2
    assert verify_token(streamlit_token, verifiers[0])
    assert verify_token(desktop_token, verifiers[1])
    assert streamlit_path.read_text(encoding="ascii").strip() == streamlit_token
    assert desktop_path.read_text(encoding="ascii").strip() == desktop_token
    assert not volume_init.initialize_desktop_credentials(api, app, combined, desktop, uid, gid)


@pytest.mark.parametrize("missing", ["token", "verifier"])
def test_desktop_partial_state_fails_closed_without_reprovision(volumes, tmp_path, missing):
    api, app = volumes
    initialize(volumes)
    combined, desktop = tmp_path / "combined", tmp_path / "desktop"
    combined.mkdir()
    desktop.mkdir()
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    volume_init.initialize_desktop_credentials(api, app, combined, desktop, uid, gid)
    verifier, token = combined / "api_tokens.json", desktop / "avalonia_api_token"
    removed, kept = (token, verifier) if missing == "token" else (verifier, token)
    removed.unlink()
    before = kept.read_bytes(), (api / "api_tokens.json").read_bytes()
    with pytest.raises(PermissionError, match="incomplete"):
        volume_init.initialize_desktop_credentials(api, app, combined, desktop, uid, gid)
    assert (kept.read_bytes(), (api / "api_tokens.json").read_bytes()) == before
    assert not removed.exists()


def test_desktop_provisioning_never_creates_streamlit_pair(volumes, tmp_path):
    combined, desktop = tmp_path / "combined", tmp_path / "desktop"
    combined.mkdir()
    desktop.mkdir()
    with pytest.raises(PermissionError):
        volume_init.initialize_desktop_credentials(*volumes, combined, desktop)
    assert not list(volumes[0].iterdir())
    assert not list(volumes[1].iterdir())


def test_desktop_rejects_changed_original_verifier(volumes, tmp_path):
    api, app = volumes
    initialize(volumes)
    combined, desktop = tmp_path / "combined", tmp_path / "desktop"
    combined.mkdir()
    desktop.mkdir()
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    volume_init.initialize_desktop_credentials(api, app, combined, desktop, uid, gid)
    original = api / "api_tokens.json"
    doc = json.loads(original.read_text(encoding="ascii"))
    doc["verifiers"].append(token_verifier("another-synthetic-token"))
    original.write_text(json.dumps(doc), encoding="ascii")
    before = (combined / "api_tokens.json").read_bytes()
    with pytest.raises(PermissionError, match="inconsistent"):
        volume_init.initialize_desktop_credentials(api, app, combined, desktop, uid, gid)
    assert (combined / "api_tokens.json").read_bytes() == before


@pytest.mark.skipif(os.name != "posix", reason="Linux volume ownership and permissions")
def test_desktop_rejects_insecure_existing_directory(volumes, tmp_path):
    initialize(volumes)
    combined, desktop = tmp_path / "combined", tmp_path / "desktop"
    combined.mkdir()
    desktop.mkdir()
    volume_init.initialize_desktop_credentials(
        *volumes, combined, desktop, os.getuid(), os.getgid()
    )
    desktop.chmod(0o755)
    with pytest.raises(PermissionError, match="Insecure"):
        volume_init.initialize_desktop_credentials(
            *volumes, combined, desktop, os.getuid(), os.getgid()
        )


def test_fresh_credentials_are_independent_and_preserved(volumes, monkeypatch):
    monkeypatch.setattr(volume_init, "generate_token", lambda: "synthetic-generated-token-" * 2)
    assert initialize(volumes)
    api, app = volumes
    verifier_path = api / "api_tokens.json"
    token_path = app / "streamlit_api_token"
    token = token_path.read_text(encoding="ascii").strip()
    assert token == "synthetic-generated-token-" * 2
    verifiers = json.loads(verifier_path.read_text(encoding="ascii"))["verifiers"]
    assert len(verifiers) == 1
    assert verify_token(token, verifiers[0])
    before = [(p.read_bytes(), p.stat().st_mtime_ns) for p in (verifier_path, token_path)]
    monkeypatch.setattr(volume_init, "generate_token", lambda: pytest.fail("unexpected rotation"))
    assert not initialize(volumes)
    assert [(p.read_bytes(), p.stat().st_mtime_ns) for p in (verifier_path, token_path)] == before
    assert not (api / "streamlit_api_token").exists()
    assert not (app / "api_tokens.json").exists()


@pytest.mark.parametrize("missing", ["api", "app"])
def test_incomplete_pair_fails_without_overwriting(volumes, missing):
    initialize(volumes)
    api, app = volumes
    verifier, token = api / "api_tokens.json", app / "streamlit_api_token"
    removed, kept = (verifier, token) if missing == "api" else (token, verifier)
    removed.unlink()
    before = kept.read_bytes()
    with pytest.raises(PermissionError, match="incomplete"):
        initialize(volumes)
    assert kept.read_bytes() == before
    assert not removed.exists()


@pytest.mark.parametrize("content", ['{"verifiers":[]}', '{"verifiers":["invalid"]}', "not json"])
def test_invalid_verifier_fails_without_overwriting(volumes, content):
    initialize(volumes)
    api, app = volumes
    verifier, token = api / "api_tokens.json", app / "streamlit_api_token"
    verifier.write_text(content, encoding="ascii")
    before = token.read_bytes()
    with pytest.raises(PermissionError):
        initialize(volumes)
    assert verifier.read_text(encoding="ascii") == content
    assert token.read_bytes() == before


def test_legacy_verifier_fails_with_reprovision_guidance_without_overwriting(volumes):
    initialize(volumes)
    api, app = volumes
    verifier = api / "api_tokens.json"
    token = app / "streamlit_api_token"
    content = json.dumps({"verifiers": ["a" * 64]})
    verifier.write_text(content, encoding="ascii")
    before_token = token.read_bytes()

    with pytest.raises(PermissionError, match="(?i)legacy.*reprovision"):
        initialize(volumes)

    assert verifier.read_text(encoding="ascii") == content
    assert token.read_bytes() == before_token


def test_mismatched_token_fails_without_overwriting(volumes):
    initialize(volumes)
    api, app = volumes
    token = app / "streamlit_api_token"
    token.write_text("unrelated-token\n", encoding="ascii")
    before = (api / "api_tokens.json").read_bytes()
    with pytest.raises(PermissionError):
        initialize(volumes)
    assert token.read_text(encoding="ascii") == "unrelated-token\n"
    assert (api / "api_tokens.json").read_bytes() == before


def test_additional_independent_verifier_is_preserved(volumes):
    initialize(volumes)
    api, _ = volumes
    verifier_path = api / "api_tokens.json"
    document = json.loads(verifier_path.read_text(encoding="ascii"))
    additional_verifier = token_verifier("different-client-token")
    document["verifiers"].append(additional_verifier)
    verifier_path.write_text(json.dumps(document), encoding="ascii")
    before = verifier_path.read_bytes()
    assert not initialize(volumes)
    assert verifier_path.read_bytes() == before


def test_interrupted_creation_leaves_incomplete_pair_blocked(volumes, monkeypatch):
    create = volume_init._create_volume_file

    def fail_app(path, content, uid, gid):
        if path.name == "streamlit_api_token":
            raise OSError("simulated write failure")
        create(path, content, uid, gid)

    monkeypatch.setattr(volume_init, "_create_volume_file", fail_app)
    with pytest.raises(OSError, match="simulated"):
        initialize(volumes)
    verifier = volumes[0] / "api_tokens.json"
    before = verifier.read_bytes()
    with pytest.raises(PermissionError, match="incomplete"):
        initialize(volumes)
    assert verifier.read_bytes() == before


def test_unexpected_content_blocks_empty_volume_reset(volumes):
    marker = volumes[0] / "unexpected"
    marker.write_text("preserve", encoding="ascii")
    with pytest.raises(PermissionError, match="not empty"):
        initialize(volumes)
    assert marker.read_text(encoding="ascii") == "preserve"


@pytest.mark.skipif(os.name != "posix", reason="Linux volume ownership and permissions")
def test_private_permissions_and_insecure_existing_state(volumes):
    initialize(volumes)
    api, app = volumes
    for path in (api, app):
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
        assert (path.stat().st_uid, path.stat().st_gid) == (os.getuid(), os.getgid())
    for path in (api / "api_tokens.json", app / "streamlit_api_token"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert (path.stat().st_uid, path.stat().st_gid) == (os.getuid(), os.getgid())
    (app / "streamlit_api_token").chmod(0o644)
    with pytest.raises(PermissionError):
        initialize(volumes)
    assert stat.S_IMODE((app / "streamlit_api_token").stat().st_mode) == 0o644


def test_compose_initializer_has_no_host_secret_bind():
    root = volume_init.Path(__file__).resolve().parents[3]
    for path in (
        root / "deploy" / "docker" / "compose.yaml",
        root / "deploy" / "podman" / "compose.podman-volumes.yaml",
    ):
        text = path.read_text(encoding="utf-8")
        initializer = text.split("  volume-init:", 1)[1].split("  api:", 1)[0]
        assert "/host-secrets" not in initializer
        assert ".secrets" not in initializer
        assert "type: bind" not in initializer
