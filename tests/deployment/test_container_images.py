import base64
import ipaddress
import json
import os
import re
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


def test_avalonia_image_pins_base_images_and_package_snapshot():
    dockerfile = (ROOT / "deploy/docker/avalonia/Dockerfile").read_text(encoding="utf-8")
    base_images = [line for line in dockerfile.splitlines() if line.startswith("FROM ")]
    assert len(base_images) == 2
    for image in base_images:
        assert re.search(r"@sha256:[0-9a-f]{64}(?:\s|$)", image)
    assert re.search(r"https://snapshot\.ubuntu\.com/ubuntu/\d{8}T\d{6}Z", dockerfile)
    restore = dockerfile.split("RUN dotnet restore", 1)[1].split("\n", 1)[0]
    publish = dockerfile.split("RUN dotnet publish", 1)[1].split("\n\n", 1)[0]
    assert dockerfile.index("packages.lock.json") < dockerfile.index("RUN dotnet restore")
    assert "--locked-mode" in restore
    assert "-r linux-x64" in restore
    assert "-p:SelfContained=true" in restore
    assert "--no-restore" in publish


def test_avalonia_image_keeps_targeted_security_fixes_in_each_stage():
    dockerfile = (ROOT / "deploy/docker/avalonia/Dockerfile").read_text(encoding="utf-8")
    build, runtime = dockerfile.split("\nFROM ", 1)
    common = ("dpkg=1.23.7ubuntu1.1", "perl-base=5.40.1-7ubuntu0.7")
    for package in common:
        assert package in build
        assert package in runtime
    for package in (
        "perl=5.40.1-7ubuntu0.7",
        "perl-modules-5.40=5.40.1-7ubuntu0.7",
        "libperl5.40=5.40.1-7ubuntu0.7",
        "curl=8.18.0-1ubuntu2.9",
        "libcurl4t64=8.18.0-1ubuntu2.9",
        "libcurl3t64-gnutls=8.18.0-1ubuntu2.9",
        "wget=1.25.0-2ubuntu4.5",
    ):
        assert package in build
    assert "apt-get purge -y git git-man liberror-perl" in build
    assert "apt-get purge -y git git-man liberror-perl" not in runtime


@pytest.mark.parametrize(
    "image_variable",
    ["RAG_TEST_AVALONIA_BUILD_IMAGE", "RAG_TEST_AVALONIA_RUNTIME_IMAGE"],
)
@pytest.mark.parametrize("check", ["passwd", "login.defs", "pebble"])
def test_avalonia_image_removes_inherited_pebble_and_updates_passwd(image_variable, check):
    image = os.environ.get(image_variable)
    if not image:
        pytest.skip(f"Set {image_variable} to a locally built Avalonia image.")
    if shutil.which("podman") is None:
        pytest.skip("Podman is unavailable.")

    if check != "pebble":
        version = subprocess.run(
            [
                "podman",
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--entrypoint",
                "dpkg-query",
                image,
                "-W",
                check,
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
        assert version.stdout.split() == [check, "1:4.17.4-2ubuntu3.2"]
    else:
        pebble = subprocess.run(
            [
                "podman",
                "run",
                "--rm",
                "--pull=never",
                "--network=none",
                "--entrypoint",
                "test",
                image,
                "!",
                "-e",
                "/usr/bin/pebble",
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert pebble.returncode == 0, pebble.stderr


@pytest.mark.parametrize(
    ("image_variable", "package", "expected_version"),
    [
        ("RAG_TEST_AVALONIA_RUNTIME_IMAGE", "dpkg", "1.23.7ubuntu1.1"),
        ("RAG_TEST_AVALONIA_RUNTIME_IMAGE", "perl-base", "5.40.1-7ubuntu0.7"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "dpkg", "1.23.7ubuntu1.1"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "perl-base", "5.40.1-7ubuntu0.7"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "perl", "5.40.1-7ubuntu0.7"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "perl-modules-5.40", "5.40.1-7ubuntu0.7"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "libperl5.40", "5.40.1-7ubuntu0.7"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "curl", "8.18.0-1ubuntu2.9"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "libcurl4t64", "8.18.0-1ubuntu2.9"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "libcurl3t64-gnutls", "8.18.0-1ubuntu2.9"),
        ("RAG_TEST_AVALONIA_BUILD_IMAGE", "wget", "1.25.0-2ubuntu4.5"),
    ],
)
def test_avalonia_image_installs_targeted_security_updates(
    image_variable, package, expected_version
):
    image = os.environ.get(image_variable)
    if not image:
        pytest.skip(f"Set {image_variable} to a locally built Avalonia image.")
    if shutil.which("podman") is None:
        pytest.skip("Podman is unavailable.")

    version = subprocess.run(
        [
            "podman",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--entrypoint",
            "dpkg-query",
            image,
            "-W",
            package,
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    actual_package, actual_version = version.stdout.split()
    assert actual_package.split(":", 1)[0] == package
    assert actual_version == expected_version


@pytest.mark.parametrize("package", ["git", "git-man", "liberror-perl"])
def test_avalonia_build_image_omits_unused_git_packages(package):
    image = os.environ.get("RAG_TEST_AVALONIA_BUILD_IMAGE")
    if not image:
        pytest.skip("Set RAG_TEST_AVALONIA_BUILD_IMAGE to a locally built SDK stage.")
    if shutil.which("podman") is None:
        pytest.skip("Podman is unavailable.")

    query = subprocess.run(
        [
            "podman",
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--entrypoint",
            "dpkg-query",
            image,
            "-W",
            package,
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert query.returncode == 1
    assert "no packages found matching" in query.stderr


def test_avalonia_image_includes_published_package_licenses_and_notices():
    dockerfile = (ROOT / "deploy/docker/avalonia/Dockerfile").read_text(encoding="utf-8")
    notices = (ROOT / "apps/dotnet-avalonia/AvaloniaApp/THIRD-PARTY-NOTICES.txt").read_text(
        encoding="utf-8"
    )
    license_text = (ROOT / "apps/dotnet-avalonia/AvaloniaApp/MIT-LICENSE.txt").read_text(
        encoding="utf-8"
    )

    assert "COPY apps/dotnet-avalonia/AvaloniaApp/MIT-LICENSE.txt" in dockerfile
    assert "licenses/MIT-LICENSE.txt" in notices
    assert "Permission is hereby granted" in license_text
    assert "The above copyright notice and this permission notice" in license_text
    for package in (
        "Avalonia.Win32",
        "MicroCom.Runtime",
        "Tmds.DBus.Protocol",
        "SkiaSharp.NativeAssets.Linux",
        "HarfBuzzSharp.NativeAssets.Linux",
    ):
        assert package in notices
    for relative_path in (
        "SkiaSharp-MIT-LICENSE.txt",
        "HarfBuzzSharp-MIT-LICENSE.txt",
        "SkiaSharp-THIRD-PARTY-NOTICES.txt",
        "HarfBuzzSharp-THIRD-PARTY-NOTICES.txt",
    ):
        assert relative_path in dockerfile


def test_avalonia_image_excludes_local_build_artifacts():
    ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "apps/dotnet-avalonia/**/bin" in ignore
    assert "apps/dotnet-avalonia/**/obj" in ignore


def test_streamlit_and_api_images_use_nonroot_users():
    app = (ROOT / "deploy/docker/streamlit/Dockerfile").read_text(encoding="utf-8")
    api = (ROOT / "deploy/docker/api/Dockerfile").read_text(encoding="utf-8")
    assert "USER app" in app
    assert "USER app" in api


@pytest.mark.parametrize(
    ("image_variable", "removed", "required"),
    [
        ("RAG_TEST_API_IMAGE", ("pip", "wheel"), ("setuptools",)),
        ("RAG_TEST_STREAMLIT_IMAGE", ("pip", "wheel", "setuptools"), ()),
    ],
)
def test_runtime_images_omit_unused_installation_tools(image_variable, removed, required):
    image = os.environ.get(image_variable)
    if not image:
        pytest.skip(f"Set {image_variable} to a locally built image.")
    if shutil.which("podman") is None:
        pytest.skip("Podman is unavailable.")

    probe = (
        "import importlib.metadata as m, importlib.util as u, sys; "
        "installed = {d.metadata['Name'].lower() for d in m.distributions()}; "
        "removed, required = sys.argv[1].split(','), sys.argv[2].split(','); "
        "found = installed.intersection(removed); "
        "missing = set(filter(None, required)).difference(installed); "
        "print('Unexpected installed tools:', ', '.join(sorted(found))); "
        "print('Missing required packages:', ', '.join(sorted(missing))); "
        "print('ensurepip present:', u.find_spec('ensurepip') is not None); "
        "sys.exit(bool(found or missing or u.find_spec('ensurepip') is not None))"
    )
    result = subprocess.run(
        [
            "podman",
            "run",
            "--rm",
            "--pull=never",
            "--network",
            "none",
            "--read-only",
            "--entrypoint",
            "python",
            image,
            "-c",
            probe,
            ",".join(removed),
            ",".join(required),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_streamlit_image_has_no_core_or_ollama_dependencies():
    dockerfile = (ROOT / "deploy/docker/streamlit/Dockerfile").read_text(encoding="utf-8")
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


def test_compose_streamlit_service_is_api_only_and_ollama_isolated():
    compose = (ROOT / "deploy/docker/compose.yaml").read_text(encoding="utf-8")
    streamlit_block = compose.split("  streamlit:", 1)[1].split("  ui-gateway:", 1)[0]
    assert "RAG_API_URL: http://api:8000" in streamlit_block
    assert "OLLAMA_URL" not in streamlit_block
    assert "REPOSITORY_ROOT" not in streamlit_block
    assert "INDEX_DIR" not in streamlit_block
    assert "http://streamlit:8501" in compose
    assert "http://app:8501" not in compose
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
    dockerfile = (ROOT / "deploy/docker/repository-sync/Dockerfile").read_text(encoding="utf-8")
    assert "deploy/docker/repository-sync/Dockerfile" in compose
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


def test_avalonia_overlay_uses_isolated_token_and_shared_loopback_gateway():
    compose = (ROOT / "deploy/docker/compose.yaml").read_text(encoding="utf-8")
    podman = (ROOT / "deploy/docker/compose.podman-volumes.yaml").read_text(encoding="utf-8")
    overlay = (ROOT / "deploy/docker/compose.avalonia.yaml").read_text(encoding="utf-8")
    gateway = (ROOT / "deploy/docker/gateway/nginx.conf").read_text(encoding="utf-8")
    assert "desktop-secrets" not in compose
    assert "desktop-secrets" not in podman
    assert "desktop-secrets:/run/secrets:ro" in overlay
    assert "127.0.0.1:${APP_PORT:-8501}:8080" in compose
    assert "AVALONIA_PORT" not in overlay
    assert "@APP_PORT@" in gateway
    assert "desktop-display:6080" in gateway
    assert "$valid_upgrade_origin" in gateway


def test_avalonia_backplane_and_antiframe_headers():
    overlay = (ROOT / "deploy/docker/compose.avalonia.yaml").read_text(encoding="utf-8")
    gateway = (ROOT / "deploy/docker/gateway/nginx.conf").read_text(encoding="utf-8")
    gateway_service = overlay.split("  ui-gateway:", 1)[1].split("\nvolumes:", 1)[0]
    assert "- desktop-backplane" in gateway_service
    assert "- ui\n" not in gateway_service
    assert "desktop-backplane:\n    internal: true" in overlay
    assert "desktop-display:6080" in (ROOT / "deploy/docker/avalonia/start.sh").read_text(
        encoding="utf-8"
    )
    assert "frame-ancestors 'none'" in gateway
    assert "X-Frame-Options" in gateway


def test_avalonia_compose_overlay_keeps_desktop_private_and_gateway_optional():
    if shutil.which("podman") is None:
        pytest.skip("Podman is unavailable.")
    result = subprocess.run(
        [
            "podman",
            "compose",
            "--env-file",
            os.devnull,
            "-f",
            "deploy/docker/compose.yaml",
            "-f",
            "deploy/docker/compose.avalonia.yaml",
            "config",
            "--format",
            "json",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
        env={**os.environ, "APP_PORT": "28539"},
    )
    config = json.loads(result.stdout)
    services = config["services"]
    networks = config["networks"]
    initializer = services["avalonia-credentials-init"]
    api = services["api"]
    desktop = services["avalonia-desktop"]
    gateway = services["ui-gateway"]

    assert initializer["network_mode"] == "none"
    assert initializer["read_only"] is True
    assert initializer["cap_drop"] == ["ALL"]
    assert set(initializer["cap_add"]) == {"CHOWN", "DAC_OVERRIDE", "FOWNER"}
    assert initializer["depends_on"]["volume-init"]["condition"] == (
        "service_completed_successfully"
    )
    assert api["environment"]["RAG_API_TOKENS_FILE"] == (
        "/run/avalonia-api-secrets/api_tokens.json"
    )
    assert api["depends_on"]["avalonia-credentials-init"]["condition"] == (
        "service_completed_successfully"
    )
    assert desktop["environment"]["RAG_API_TOKEN_FILE"] == ("/run/secrets/avalonia_api_token")
    assert desktop["read_only"] is True
    assert desktop["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in desktop["security_opt"]
    assert not desktop.get("ports")
    assert set(desktop["networks"]) == {"ui", "desktop-backplane"}
    assert networks["ui"]["internal"] is True
    assert networks["desktop-backplane"]["internal"] is True

    def mount(service, target):
        return next(volume for volume in service["volumes"] if volume["target"] == target)

    init_desktop_secret = mount(initializer, "/run/desktop-secrets")
    desktop_secret = mount(desktop, "/run/secrets")
    assert init_desktop_secret["source"] == desktop_secret["source"]
    assert init_desktop_secret["type"] == "volume"
    assert not init_desktop_secret.get("read_only", False)
    assert desktop_secret["read_only"] is True
    assert desktop_secret["type"] == "volume"
    assert config["volumes"]["desktop-secrets"]["name"].endswith("_desktop-secrets")
    api_secret = mount(api, "/run/avalonia-api-secrets")
    assert api_secret["read_only"] is True
    assert api_secret["type"] == "volume"
    assert config["volumes"]["avalonia-api-secrets"]["name"].endswith("_avalonia-api-secrets")

    assert "desktop-backplane" in gateway["networks"]
    assert gateway["ports"][0]["host_ip"] == "127.0.0.1"
    assert "avalonia-desktop" not in gateway.get("depends_on", {})


@pytest.mark.skipif(
    os.environ.get("RAG_RUN_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_CONTAINER_TESTS=1 to test the isolated Avalonia gateway with Podman.",
)
def test_avalonia_gateway_checks_exact_host_and_upgrade_origin():
    config = (ROOT / "deploy/docker/gateway/nginx.conf").read_text(encoding="utf-8")
    config = config.replace(
        "    server {\n",
        "    server { listen 8081; location = /unavailable { return 502; } "
        "location / { return 204; } }\n    server {\n",
        1,
    ).replace("desktop-display:6080", "127.0.0.1:8081")
    script = (ROOT / "deploy/docker/gateway/start.sh").read_text(encoding="utf-8")
    script = script.replace("/etc/nginx/nginx.conf", "/tmp/gateway-template.conf")
    encode = lambda value: base64.b64encode(value.encode()).decode("ascii")  # noqa: E731
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    wrong_port = 6081 if port == 6080 else 6080
    suffix = uuid.uuid4().hex[:12]
    name = "rag-avalonia-gateway-test-" + suffix
    network = name + "-network"
    network_created = False
    network_id = None
    container_id = None
    try:
        subprocess.run(
            ["podman", "network", "create", network],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        network_created = True
        network_id = subprocess.run(
            ["podman", "network", "inspect", "--format", "{{.ID}}", network],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
        if not network_id:
            raise AssertionError("Podman did not return the created network ID.")
        creation = subprocess.run(
            [
                "podman",
                "create",
                "--pull=never",
                "--name",
                name,
                "--network",
                network,
                "--cpus",
                "1",
                "--memory",
                "256m",
                "--pids-limit",
                "64",
                "-p",
                f"127.0.0.1:{port}:8080",
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=16m",
                "--cap-drop",
                "ALL",
                "--user",
                "101:101",
                "-e",
                f"APP_PORT={port}",
                "-e",
                f"CONFIG={encode(config)}",
                "-e",
                f"SCRIPT={encode(script)}",
                "--entrypoint",
                "/bin/sh",
                "docker.io/library/nginx@sha256:4870c12cd2ca986de501a804b4f506ad3875a0b1874940ba0a2c7f763f1855b2",
                "-c",
                'echo "$CONFIG" | base64 -d > /tmp/gateway-template.conf; '
                'echo "$SCRIPT" | base64 -d > /tmp/gateway-start.sh; '
                'exec sh /tmp/gateway-start.sh -g "daemon off;"',
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        if creation.returncode == 0:
            candidate = creation.stdout.strip()
            if re.fullmatch(r"[0-9a-f]{12,64}", candidate):
                container_id = candidate
        if creation.returncode != 0:
            raise AssertionError(f"podman create failed: {creation.stdout}{creation.stderr}")
        if container_id is None:
            raise AssertionError("Podman did not return the ID of the created container.")
        subprocess.run(
            ["podman", "start", container_id],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        ready = False
        for attempt in range(60):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=1) as connection:
                    connection.sendall(
                        f"GET /avalonia/test HTTP/1.1\r\nHost: localhost:{port}\r\n\r\n".encode(
                            "ascii"
                        )
                    )
                    if connection.recv(4096).startswith(b"HTTP/1.1 204 "):
                        ready = True
                        break
            except OSError:
                pass
            time.sleep(0.25)
        if not ready:
            logs = subprocess.run(
                ["podman", "logs", container_id], capture_output=True, text=True, timeout=30
            )
            raise AssertionError(f"Avalonia gateway did not become ready: {logs.stderr}")
        for host, upgrade, origin, status in (
            (f"localhost:{port}", None, None, b"204"),
            (f"127.0.0.1:{port}", "websocket", f"http://127.0.0.1:{port}", b"204"),
            (f"localhost:{port}", "WebSocket", f"http://localhost:{port}", b"204"),
            ("localhost", None, None, b"403"),
            (f"localhost:{wrong_port}", None, None, b"403"),
            ("attacker.invalid", None, None, b"403"),
            (f"localhost:{port}", "WebSocket", None, b"403"),
            (f"localhost:{port}", "websocket", f"http://localhost:{wrong_port}", b"403"),
            (f"localhost:{port}", "websocket", f"https://localhost:{port}", b"403"),
            (f"localhost:{port}", "other", "http://attacker.invalid", b"403"),
        ):
            with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
                headers = f"GET /avalonia/test HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n"
                if upgrade:
                    headers += f"Upgrade: {upgrade}\r\n"
                if origin:
                    headers += f"Origin: {origin}\r\n"
                connection.sendall((headers + "\r\n").encode("ascii"))
                try:
                    response = connection.recv(4096)
                except OSError as error:
                    logs = subprocess.run(
                        ["podman", "logs", container_id],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    raise AssertionError(
                        f"Gateway timed out for {(host, upgrade, origin)}: "
                        f"{logs.stdout}{logs.stderr}"
                    ) from error
                assert response.split(b" ", 2)[1] == status, (host, upgrade, origin, response)
        with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
            connection.sendall(
                f"GET /avalonia/unavailable HTTP/1.1\r\nHost: localhost:{port}\r\n\r\n".encode(
                    "ascii"
                )
            )
            response = connection.recv(4096)
            assert response.startswith(b"HTTP/1.1 503 "), response
            assert b"Avalonia unavailable" in response
    finally:
        if container_id is not None:
            subprocess.run(["podman", "rm", "-f", container_id], capture_output=True, timeout=30)
        if network_created:
            subprocess.run(
                ["podman", "network", "rm", network_id or network],
                capture_output=True,
                timeout=30,
            )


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
    assert not services["streamlit"].get("ports")
    assert set(services["streamlit"]["networks"]) == {"ui"}
    assert set(gateway["networks"]) == {"ui", "ui-ingress"}
    assert config["networks"]["ui"]["internal"] is True
    assert gateway["ports"][0]["host_ip"] == "127.0.0.1"
    assert str(gateway["ports"][0]["published"]) == "28501"
    assert gateway["ports"][0]["target"] == 8080
    assert not services["api"].get("ports")
    assert not services["ollama"].get("ports")
    assert gateway["read_only"] is True
    assert gateway["depends_on"]["streamlit"]["restart"] is True
    assert not gateway.get("volumes", [])


@pytest.mark.skipif(
    os.environ.get("RAG_RUN_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_CONTAINER_TESTS=1 to test the built Streamlit image with Podman.",
)
def test_read_only_streamlit_initializes_custom_theme():
    name = "rag-theme-test-" + uuid.uuid4().hex[:12]
    creation = subprocess.run(
        [
            "podman",
            "create",
            "--pull=never",
            "--name",
            name,
            "--network",
            "none",
            "--cpus",
            "1",
            "--memory",
            "512m",
            "--pids-limit",
            "128",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m",
            "--cap-drop",
            "ALL",
            "-e",
            "RAG_API_URL=http://127.0.0.1:8000",
            os.environ.get("RAG_TEST_STREAMLIT_IMAGE", "repo-rag:local"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    candidate = creation.stdout.strip() if creation.returncode == 0 else ""
    container_id = candidate if re.fullmatch(r"[0-9a-f]{12,64}", candidate) else None
    try:
        if creation.returncode != 0:
            raise AssertionError(f"podman create failed: {creation.stdout}{creation.stderr}")
        if container_id is None:
            raise AssertionError("Podman did not return the ID of the created container.")
        subprocess.run(
            ["podman", "start", container_id],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        probe = """
import time
import urllib.request
from websockets.sync.client import connect
from streamlit.proto.BackMsg_pb2 import BackMsg
from streamlit.proto.ForwardMsg_pb2 import ForwardMsg

for attempt in range(60):
    try:
        urllib.request.urlopen("http://127.0.0.1:8501/streamlit/_stcore/health", timeout=1)
        break
    except OSError:
        time.sleep(0.5)
else:
    raise RuntimeError("Streamlit did not become ready")

with connect("ws://127.0.0.1:8501/streamlit/_stcore/stream", subprotocols=["streamlit"]) as ws:
    request = BackMsg()
    request.rerun_script.query_string = ""
    ws.send(request.SerializeToString())
    theme_seen = False
    for _ in range(300):
        message = ForwardMsg()
        message.ParseFromString(ws.recv(timeout=5))
        kind = message.WhichOneof("type")
        if kind == "new_session":
            theme = message.new_session.custom_theme
            assert theme.background_color == "#081426", theme
            assert theme.base == theme.DARK, theme
            theme_seen = True
        elif kind == "delta" and message.delta.new_element.HasField("exception"):
            raise AssertionError(str(message.delta.new_element.exception))
        elif kind == "script_finished":
            assert theme_seen, "Streamlit did not send its initial theme"
            assert message.script_finished == ForwardMsg.FINISHED_SUCCESSFULLY, message
            break
    else:
        raise AssertionError("Streamlit did not finish its initial script")
"""
        result = subprocess.run(
            ["podman", "exec", "-i", container_id, "python", "-"],
            input=probe,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
    finally:
        if container_id is not None:
            subprocess.run(["podman", "rm", "-f", container_id], capture_output=True, timeout=30)


@pytest.mark.skipif(
    os.environ.get("RAG_RUN_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_CONTAINER_TESTS=1 to test the built gateway image with Podman.",
)
def test_ui_gateway_config_works_without_root_or_writable_root_filesystem():
    name = "rag-gateway-config-test-" + uuid.uuid4().hex[:12]
    network = name + "-network"
    subprocess.run(
        ["podman", "network", "create", "--internal", network],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    network_id = None
    try:
        network_id = subprocess.run(
            ["podman", "network", "inspect", "--format", "{{.ID}}", network],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout.strip()
        result = subprocess.run(
            [
                "podman",
                "run",
                "--rm",
                "--pull=never",
                "--name",
                name,
                "--network",
                network,
                "--cpus",
                "1",
                "--memory",
                "128m",
                "--pids-limit",
                "32",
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
    finally:
        subprocess.run(
            ["podman", "network", "rm", network_id or network],
            capture_output=True,
            timeout=30,
        )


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

    def create_network(name, *options):
        podman("network", "create", *options, name)
        networks.append(name)
        network_id = podman("network", "inspect", "--format", "{{.ID}}", name).stdout.strip()
        if network_id:
            networks[-1] = network_id

    def create_container(name, *options):
        result = subprocess.run(
            ["podman", "create", "--name", name, *options],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        candidate = result.stdout.strip() if result.returncode == 0 else ""
        container_id = candidate if re.fullmatch(r"[0-9a-f]{12,64}", candidate) else None
        if container_id is not None:
            containers.append(container_id)
        if result.returncode != 0:
            raise AssertionError(f"podman create failed: {result.stdout}{result.stderr}")
        if container_id is None:
            raise AssertionError("Podman did not return the ID of the created container.")
        podman("start", container_id)
        return container_id

    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    try:
        create_network(internal, "--internal")
        create_network(ingress)
        app_id = create_container(
            app,
            "--pull=never",
            "--network",
            internal + ":alias=streamlit",
            "--cpus",
            "1",
            "--memory",
            "512m",
            "--pids-limit",
            "128",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m",
            "--cap-drop",
            "ALL",
            "-e",
            "RAG_API_URL=http://127.0.0.1:8000",
            "repo-rag:local",
        )
        create_container(
            gateway,
            "--pull=never",
            "--network",
            internal,
            "--network",
            ingress,
            "--cpus",
            "1",
            "--memory",
            "128m",
            "--pids-limit",
            "64",
            "-p",
            f"127.0.0.1:{port}:8080",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=16m",
            "--cap-drop",
            "ALL",
            "-e",
            f"APP_PORT={port}",
            "repo-rag-ui-gateway:local",
        )
        for _ in range(60):
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/streamlit/_stcore/health", timeout=1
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
                        "GET /streamlit/_stcore/stream HTTP/1.1\r\n"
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
            podman("inspect", app_id, "--format", "{{json .NetworkSettings.Networks}}").stdout
        )
        replacement_ip = str(ipaddress.ip_address(addresses[internal]["IPAddress"]) + 20)
        podman("rm", "-f", app_id)
        containers.remove(app_id)
        replacement = prefix + "-replacement"
        create_container(
            replacement,
            "--pull=never",
            "--network",
            internal + ":alias=streamlit",
            "--ip",
            replacement_ip,
            "--cpus",
            "1",
            "--memory",
            "512m",
            "--pids-limit",
            "128",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=128m",
            "--cap-drop",
            "ALL",
            "-e",
            "RAG_API_URL=http://127.0.0.1:8000",
            "repo-rag:local",
        )
        for _ in range(30):
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/streamlit/_stcore/health", timeout=1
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
