"""Opt-in disposable Podman probes; never mount project data or credentials."""

import base64
import json
import os
import re
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NGINX = (
    "docker.io/library/nginx@sha256:"
    "4870c12cd2ca986de501a804b4f506ad3875a0b1874940ba0a2c7f763f1855b2"
)
PYTHON = "docker.io/library/python:3.11.11-slim-bookworm"
container_probe = pytest.mark.skipif(
    os.environ.get("RAG_RUN_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_CONTAINER_TESTS=1 to run isolated Podman probes.",
)


@pytest.fixture
def resources():
    owner = uuid.uuid4().hex
    prefix = "rag-isolated-probe-" + owner[:12]
    containers = []
    networks = []
    volumes = []

    def podman(*args):
        return subprocess.run(
            ["podman", *args], check=True, capture_output=True, text=True, timeout=60
        ).stdout.strip()

    class Resources:
        def network(self, suffix, *options):
            name = prefix + "-" + suffix
            podman("network", "create", "--label", f"rag-probe-owner={owner}", *options, name)
            networks.append(name)
            network_id = podman("network", "inspect", "--format", "{{.ID}}", name)
            if not re.fullmatch(r"[0-9a-f]{12,64}", network_id):
                raise AssertionError(f"Unrecognized network ID: {network_id!r}; inspect {name}")
            return name

        def volume(self, suffix):
            name = prefix + "-" + suffix
            podman("volume", "create", "--label", f"rag-probe-owner={owner}", name)
            actual_owner = podman(
                "volume", "inspect", "--format", '{{index .Labels "rag-probe-owner"}}', name
            )
            if actual_owner != owner:
                raise AssertionError(f"Volume ownership could not be verified: {name}")
            volumes.append(name)
            return name

        def container(self, suffix, *options):
            candidate = podman(
                "create",
                "--pull=never",
                "--name",
                prefix + "-" + suffix,
                "--cpus",
                "1",
                "--memory",
                "256m",
                "--pids-limit",
                "64",
                *options,
            )
            if not re.fullmatch(r"[0-9a-f]{12,64}", candidate):
                raise AssertionError(f"Unrecognized container ID: {candidate!r}")
            containers.append(candidate)
            return candidate

    Resources.podman = staticmethod(podman)

    yield Resources()

    errors = []
    for container_id in reversed(containers):
        result = subprocess.run(
            ["podman", "rm", "-f", container_id], capture_output=True, text=True, timeout=60
        )
        if result.returncode:
            errors.append(result.stderr)
    for name in reversed(networks):
        result = subprocess.run(
            [
                "podman",
                "network",
                "inspect",
                "--format",
                '{{.ID}} {{index .Labels "rag-probe-owner"}}',
                name,
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        identity = result.stdout.split()
        if (
            result.returncode
            or len(identity) != 2
            or not re.fullmatch(r"[0-9a-f]{12,64}", identity[0])
            or identity[1] != owner
        ):
            errors.append(f"Network ownership could not be verified: {name}")
            continue
        result = subprocess.run(
            ["podman", "network", "rm", identity[0]], capture_output=True, text=True, timeout=60
        )
        if result.returncode:
            errors.append(result.stderr)
    for name in reversed(volumes):
        result = subprocess.run(
            [
                "podman",
                "volume",
                "inspect",
                "--format",
                '{{index .Labels "rag-probe-owner"}}',
                name,
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode or result.stdout.strip() != owner:
            errors.append(f"Volume ownership could not be verified: {name}")
            continue
        result = subprocess.run(
            ["podman", "volume", "rm", name], capture_output=True, text=True, timeout=60
        )
        if result.returncode:
            errors.append(result.stderr)
    assert not errors, "Synthetic resource cleanup failed: " + "; ".join(errors)


@pytest.mark.parametrize("existing_owner", ["different-owner", ""])
def test_volume_collision_fails_before_use_or_cleanup(monkeypatch, existing_owner):
    calls = []

    def fake_run(args, **kwargs):
        calls.append(args)
        if args[1:3] == ["volume", "create"]:
            return subprocess.CompletedProcess(args, 0, stdout=args[-1] + "\n", stderr="")
        if args[1:3] == ["volume", "inspect"]:
            return subprocess.CompletedProcess(args, 0, stdout=existing_owner + "\n", stderr="")
        raise AssertionError(f"Unexpected Podman operation: {args}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    fixture = resources.__wrapped__()
    probe_resources = next(fixture)
    try:
        with pytest.raises(AssertionError, match="Volume ownership could not be verified"):
            probe_resources.volume("desktop")
        with pytest.raises(StopIteration):
            next(fixture)
        assert [args[1:3] for args in calls] == [
            ["volume", "create"],
            ["volume", "inspect"],
        ]
    finally:
        fixture.close()


@container_probe
def test_gateway_survives_mock_desktop_shutdown(resources):
    backplane = resources.network("backplane", "--internal")
    ingress = resources.network("ingress")
    server = (
        "import http.server,sys; "
        "http.server.HTTPServer(('0.0.0.0',int(sys.argv[1])),"
        "type('Handler',(http.server.BaseHTTPRequestHandler,),"
        "{'do_GET':lambda self:(self.send_response(200),self.end_headers(),"
        "self.wfile.write(sys.argv[2].encode()))})).serve_forever()"
    )
    for name, alias, port in (
        ("desktop", "desktop-display", "6080"),
        ("streamlit", "streamlit", "8501"),
    ):
        container = resources.container(
            name,
            "--network",
            f"{backplane}:alias={alias}",
            "--read-only",
            "--cap-drop",
            "ALL",
            PYTHON,
            "python",
            "-c",
            server,
            port,
            name,
        )
        resources.podman("start", container)
        if name == "desktop":
            desktop_id = container

    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    config = (ROOT / "deploy/docker/gateway/nginx.conf").read_text(encoding="utf-8")
    script = (ROOT / "deploy/docker/gateway/start.sh").read_text(encoding="utf-8")
    config = config.replace("/tmp/", "/run/probe-work/")
    script = script.replace("/tmp/", "/run/probe-work/").replace(
        "/etc/nginx/nginx.conf", "/run/probe-work/template.conf"
    )
    encode = lambda value: base64.b64encode(value.encode()).decode("ascii")  # noqa: E731
    gateway = resources.container(
        "gateway",
        "--network",
        backplane,
        "--network",
        ingress,
        "-p",
        f"127.0.0.1:{port}:8080",
        "--read-only",
        "--tmpfs",
        "/run/probe-work:rw,noexec,nosuid,size=16m,mode=1777",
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
        NGINX,
        "-c",
        'echo "$CONFIG" | base64 -d > /run/probe-work/template.conf; '
        'echo "$SCRIPT" | base64 -d > /run/probe-work/start.sh; '
        'exec sh /run/probe-work/start.sh -g "daemon off;"',
    )
    resources.podman("start", gateway)

    def get(path):
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}")
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    for _ in range(60):
        try:
            if get("/avalonia/test") == (200, b"desktop") and get("/streamlit/test") == (
                200,
                b"streamlit",
            ):
                break
        except OSError:
            pass
        time.sleep(0.25)
    else:
        raise AssertionError("Gateway and both mock upstreams did not become ready")

    resources.podman("stop", "--time", "3", desktop_id)
    status, body = get("/avalonia/test")
    assert status == 503 and b"Avalonia unavailable" in body
    assert get("/streamlit/test") == (200, b"streamlit")
    assert resources.podman("inspect", "--format", "{{.State.Running}}", gateway) == "true"


@container_probe
def test_internal_network_has_no_non_loopback_default_route(resources):
    network = resources.network("internal", "--internal")
    probe = (
        "from pathlib import Path; "
        "v4=[line.split() for line in Path('/proc/net/route').read_text().splitlines()[1:] "
        "if line.split()]; "
        "p=Path('/proc/net/ipv6_route'); "
        "v6=[line.split() for line in p.read_text().splitlines() if line.split()] "
        "if p.exists() else []; "
        "assert not [r for r in v4 if r[1]=='00000000' and r[0]!='lo']; "
        "assert not [r for r in v6 if r[0]=='0'*32 and r[1]=='00' and r[-1]!='lo']"
    )
    container = resources.container(
        "routes",
        "--network",
        network,
        "--read-only",
        "--cap-drop",
        "ALL",
        PYTHON,
        "python",
        "-c",
        probe,
    )
    resources.podman("start", "--attach", container)


@container_probe
def test_credential_initializers_preserve_synthetic_volumes(resources):
    volumes = [resources.volume(name) for name in ("api", "app", "combined", "desktop")]
    probe = """
import hashlib, json, stat, sys
from pathlib import Path
from rag_repo.api.auth import verify_token
from rag_repo.api.volume_init import initialize_credentials, initialize_desktop_credentials
paths = [Path('/probe') / name for name in ('api', 'app', 'combined', 'desktop')]
api, app, combined, desktop = paths
expected_new = sys.argv[1] == 'first'
assert initialize_credentials(api, app, 1000, 1000) == expected_new
assert initialize_desktop_credentials(api, app, combined, desktop, 1000, 1000) == expected_new
files = [api / 'api_tokens.json', app / 'streamlit_api_token',
         combined / 'api_tokens.json', desktop / 'avalonia_api_token']
streamlit = files[1].read_text().strip()
avalonia = files[3].read_text().strip()
verifiers = json.loads(files[2].read_text())['verifiers']
assert streamlit != avalonia and len(verifiers) == 2
assert verify_token(streamlit, verifiers[0]) and verify_token(avalonia, verifiers[1])
snapshot = []
for path in files:
    info = path.stat()
    assert (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (1000, 1000, 0o600)
    snapshot.append([hashlib.sha256(path.read_bytes()).hexdigest(), info.st_mtime_ns,
                     info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)])
print(json.dumps(snapshot))
"""
    snapshots = []
    for phase in ("first", "second"):
        options = ["--network", "none", "--user", "0:0", "--read-only"]
        for name, volume in zip(("api", "app", "combined", "desktop"), volumes, strict=True):
            options.extend(["--mount", f"type=volume,source={volume},destination=/probe/{name}"])
        container = resources.container(
            phase, *options, "--entrypoint", "python", "repo-api:local", "-c", probe, phase
        )
        snapshots.append(json.loads(resources.podman("start", "--attach", container)))
    assert snapshots[0] == snapshots[1]
