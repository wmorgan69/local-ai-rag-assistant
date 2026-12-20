import ipaddress
import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_streamlit_and_api_images_use_nonroot_users():
    app = (ROOT / "deploy/docker/Dockerfile").read_text(encoding="utf-8")
    api = (ROOT / "deploy/docker/Dockerfile.api").read_text(encoding="utf-8")
    assert "USER app" in app
    assert "USER app" in api


def test_streamlit_image_has_no_core_or_ollama_dependencies():
    dockerfile = (ROOT / "deploy/docker/Dockerfile").read_text(encoding="utf-8")
    requirements = (ROOT / "requirements-streamlit.txt").read_text(encoding="utf-8")
    assert "rag_repo/core" not in dockerfile
    assert "requirements-core.txt" not in dockerfile
    assert "torch==" not in requirements
    assert "faiss" not in requirements


def test_streamlit_mobile_layout_is_explicit_and_source_wrap_is_enabled():
    app = (ROOT / "apps/streamlit/src/rag_ui/app.py").read_text(encoding="utf-8")
    assert "max-width: 767px" in app
    assert "flex-direction: column" in app
    assert "wrap_lines=True" in app


def test_compose_app_is_api_only_and_ollama_isolated():
    compose = (ROOT / "deploy/docker/compose.yaml").read_text(encoding="utf-8")
    app_block = compose.split("  app:", 1)[1].split("  mcp:", 1)[0]
    assert "RAG_API_URL: http://api:8000" in app_block
    assert "OLLAMA_URL" not in app_block
    assert "REPOSITORY_ROOT" not in app_block
    assert "INDEX_DIR" not in app_block
    assert "  backend:" in compose
    assert "  ui:" in compose


def test_podman_override_maps_fresh_volumes_and_named_credentials():
    compose = (ROOT / "deploy/docker/compose.podman-volumes.yaml").read_text(encoding="utf-8")
    assert "index-data:/data" in compose
    assert "embedding-models:/models" in compose
    assert "api-secrets:/run/secrets:ro" in compose
    assert "streamlit-secrets:/run/secrets:ro" not in compose
    assert ":U" not in compose


def test_managed_sync_has_dedicated_core_image():
    compose = (ROOT / "deploy/docker/compose.git.yaml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "deploy/docker/Dockerfile.sync").read_text(encoding="utf-8")
    assert "Dockerfile.sync" in compose
    assert "rag_repo/core" in dockerfile
    assert "USER app" in dockerfile
    assert "requirements-core.txt" not in dockerfile


def test_volume_initializer_and_podman_volume_mapping_are_defined():
    compose = (ROOT / "deploy/docker/compose.yaml").read_text(encoding="utf-8")
    podman = (ROOT / "deploy/docker/compose.podman-volumes.yaml").read_text(encoding="utf-8")
    assert "volume-init:" in compose
    assert "api-secrets:/run/secrets:ro" in compose
    assert "streamlit-secrets:/run/secrets:ro" in compose
    assert ":U" not in podman
    assert "rag_repo.api.volume_init" in podman


def test_compose_uses_named_credential_and_volume_initialization():
    compose = (ROOT / "deploy/docker/compose.yaml").read_text(encoding="utf-8")
    assert "api-secrets:/run/secrets:ro" in compose
    assert "streamlit-secrets:/run/secrets:ro" in compose
    assert "api-secrets:" in compose
    assert "streamlit-secrets:" in compose
    assert "chown -R" not in compose


@pytest.mark.parametrize("engine", ["docker", "podman"])
def test_compose_publishes_only_a_localhost_ui_gateway(engine):
    if shutil.which(engine) is None:
        pytest.skip(f"{engine} is unavailable.")
    overlays = []
    if engine == "podman":
        overlays = ["-f", "deploy/docker/compose.podman-volumes.yaml"]
    result = subprocess.run(
        [
            engine,
            "compose",
            "-f",
            "deploy/docker/compose.yaml",
            *overlays,
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        env={**os.environ, "APP_PORT": "28501"},
    )
    config = json.loads(result.stdout)
    services = config["services"]
    gateway = services["ui-gateway"]
    assert not services["app"].get("ports")
    assert set(services["app"]["networks"]) == {"ui"}
    assert set(gateway["networks"]) == {"ui", "ui-ingress"}
    assert config["networks"]["ui"]["internal"] is True
    assert gateway["ports"][0]["host_ip"] == "127.0.0.1"
    assert str(gateway["ports"][0]["published"]) == "28501"
    assert gateway["ports"][0]["target"] == 8080
    assert not services["api"].get("ports")
    assert not services["ollama"].get("ports")
    assert gateway["read_only"] is True
    assert gateway["depends_on"]["app"]["restart"] is True
    assert not gateway.get("volumes", [])


@pytest.mark.skipif(
    os.environ.get("RAG_RUN_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_CONTAINER_TESTS=1 to test the built Streamlit image with Podman.",
)
def test_read_only_streamlit_initializes_custom_theme():
    name = "rag-theme-test-" + uuid.uuid4().hex[:12]
    container = subprocess.run(
        [
            "podman",
            "run",
            "-d",
            "--name",
            name,
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m",
            "--cap-drop",
            "ALL",
            "-e",
            "RAG_API_URL=http://127.0.0.1:8000",
            "repo-rag:local",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert container.stdout.strip()
    try:
        probe = """
import time
import urllib.request
from websockets.sync.client import connect
from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

for attempt in range(60):
    try:
        urllib.request.urlopen("http://127.0.0.1:8501/_stcore/health", timeout=1)
        break
    except OSError:
        time.sleep(0.5)
else:
    raise RuntimeError("Streamlit did not become ready")

with connect("ws://127.0.0.1:8501/_stcore/stream", subprotocols=["streamlit"]) as ws:
    request = BackMsg()
    request.rerun_script.query_string = ""
    ws.send(request.SerializeToString())
    for _ in range(300):
        message = ForwardMsg()
        message.ParseFromString(ws.recv(timeout=5))
        if message.WhichOneof("type") == "new_session":
            theme = message.new_session.custom_theme
            assert theme.background_color == "#081426", theme
            assert theme.base == theme.DARK, theme
            break
    else:
        raise AssertionError("Streamlit did not send its initial theme")
"""
        result = subprocess.run(
            ["podman", "exec", "-i", name, "python", "-"],
            input=probe,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        subprocess.run(["podman", "rm", "-f", name], capture_output=True, timeout=30)


@pytest.mark.skipif(
    os.environ.get("RAG_RUN_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_CONTAINER_TESTS=1 to test the built gateway image with Podman.",
)
def test_ui_gateway_config_works_without_root_or_writable_root_filesystem():
    result = subprocess.run(
        [
            "podman",
            "run",
            "--rm",
            "--network",
            "podman",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=16m",
            "--cap-drop",
            "ALL",
            "repo-rag-ui-gateway:local",
            "-t",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(
    os.environ.get("RAG_RUN_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_CONTAINER_TESTS=1 to test the Podman UI gateway.",
)
def test_ui_gateway_forwards_http_and_websocket_from_localhost():
    prefix = "rag-gateway-test-" + uuid.uuid4().hex[:12]
    internal, ingress = prefix + "-internal", prefix + "-ingress"
    app, gateway = prefix + "-app", prefix + "-gateway"
    networks = []
    containers = []

    def podman(*args):
        return subprocess.run(
            ["podman", *args], capture_output=True, text=True, check=True, timeout=30
        )

    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    try:
        podman("network", "create", "--internal", internal)
        networks.append(internal)
        podman("network", "create", ingress)
        networks.append(ingress)
        podman(
            "run",
            "-d",
            "--name",
            app,
            "--network",
            internal + ":alias=app",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m",
            "--cap-drop",
            "ALL",
            "-e",
            "RAG_API_URL=http://127.0.0.1:8000",
            "repo-rag:local",
        )
        containers.append(app)
        podman(
            "run",
            "-d",
            "--name",
            gateway,
            "--network",
            internal,
            "--network",
            ingress,
            "-p",
            f"127.0.0.1:{port}:8080",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=16m",
            "--cap-drop",
            "ALL",
            "repo-rag-ui-gateway:local",
        )
        containers.append(gateway)
        for _ in range(60):
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/_stcore/health", timeout=1
                ) as response:
                    assert response.read() == b"ok"
                break
            except (OSError, urllib.error.HTTPError):
                time.sleep(0.5)
        else:
            raise AssertionError("Gateway did not serve Streamlit health over localhost")

        for host, origin, expected in (
            (f"127.0.0.1:{port}", f"http://127.0.0.1:{port}", b"HTTP/1.1 101 "),
            (f"localhost:{port}", f"http://localhost:{port}", b"HTTP/1.1 101 "),
            (f"127.0.0.1:{port}", "https://example.invalid", b"HTTP/1.1 403 "),
            ("attacker.invalid", None, b"HTTP/1.1 403 "),
            ("attacker.invalid", "http://attacker.invalid", b"HTTP/1.1 403 "),
        ):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
                origin_header = f"Origin: {origin}\r\n" if origin is not None else ""
                connection.sendall(
                    (
                        "GET /_stcore/stream HTTP/1.1\r\n"
                        f"Host: {host}\r\n"
                        f"{origin_header}"
                        "Upgrade: websocket\r\n"
                        "Connection: Upgrade\r\n"
                        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                        "Sec-WebSocket-Version: 13\r\n"
                        "Sec-WebSocket-Protocol: streamlit\r\n\r\n"
                    ).encode("ascii")
                )
                assert connection.recv(4096).startswith(expected), (host, origin)

        addresses = json.loads(
            podman("inspect", app, "--format", "{{json .NetworkSettings.Networks}}").stdout
        )
        replacement_ip = str(ipaddress.ip_address(addresses[internal]["IPAddress"]) + 20)
        podman("rm", "-f", app)
        containers.remove(app)
        replacement = prefix + "-replacement"
        podman(
            "run",
            "-d",
            "--name",
            replacement,
            "--network",
            internal + ":alias=app",
            "--ip",
            replacement_ip,
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m",
            "--cap-drop",
            "ALL",
            "-e",
            "RAG_API_URL=http://127.0.0.1:8000",
            "repo-rag:local",
        )
        containers.append(replacement)
        for _ in range(30):
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/_stcore/health", timeout=1
                ) as response:
                    assert response.read() == b"ok"
                break
            except (OSError, urllib.error.HTTPError):
                time.sleep(0.5)
        else:
            raise AssertionError("Gateway did not discover the replacement Streamlit container")
    finally:
        for container in reversed(containers):
            subprocess.run(["podman", "rm", "-f", container], capture_output=True, timeout=30)
        for network in reversed(networks):
            subprocess.run(["podman", "network", "rm", network], capture_output=True, timeout=30)
