import os
import re
import shutil
import subprocess
import time
import uuid

import pytest

IMAGE = os.environ.get("RAG_TEST_AVALONIA_RUNTIME_IMAGE", "repo-rag-avalonia:local")
STARTUP_TIMEOUT = 30


@pytest.mark.skipif(
    os.environ.get("RAG_RUN_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_CONTAINER_TESTS=1 to test the isolated Avalonia container with Podman.",
)
@pytest.mark.parametrize(
    ("shutdown_mode", "expected_exit", "expected_log"),
    [
        ("signal", 0, None),
        ("worker-failure", 1, "A required desktop component exited"),
    ],
)
def test_avalonia_desktop_supervises_components_and_shuts_down(
    shutdown_mode, expected_exit, expected_log
):
    if shutil.which("podman") is None:
        pytest.skip("Podman is unavailable.")
    image = subprocess.run(["podman", "image", "exists", IMAGE], check=False, timeout=30)
    if image.returncode != 0:
        pytest.skip(f"{IMAGE} is not cached; this test does not pull images.")

    name = "rag-avalonia-lifecycle-" + uuid.uuid4().hex[:12]
    container_id = None
    try:
        creation = subprocess.run(
            [
                "podman",
                "create",
                "--pull=never",
                "--name",
                name,
                "--network",
                "none",
                "--add-host",
                "desktop-display:127.0.0.1",
                "--cpus",
                "1",
                "--memory",
                "768m",
                "--pids-limit",
                "128",
                "--read-only",
                "--tmpfs",
                "/tmp:rw,noexec,nosuid,size=256m",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges:true",
                "-e",
                "XDG_RUNTIME_DIR=/tmp/runtime",
                "-e",
                "RAG_API_URL=http://127.0.0.1:8000",
                "-e",
                "RAG_API_TOKEN_FILE=/run/secrets/avalonia_api_token",
                IMAGE,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        candidate = creation.stdout.strip() if creation.returncode == 0 else ""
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
        for _ in range(STARTUP_TIMEOUT):
            running = subprocess.run(
                ["podman", "inspect", "--format", "{{.State.Running}}", container_id],
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            if running.stdout.strip() != "true":
                break
            probe = subprocess.run(
                [
                    "podman",
                    "exec",
                    container_id,
                    "sh",
                    "-c",
                    "test -S /tmp/.X11-unix/X99 && "
                    'python3 -c "import socket; '
                    "s=socket.create_connection(('127.0.0.1',5900),timeout=2); "
                    "assert s.recv(12).startswith(b'RFB '); s.close()\" && "
                    "curl --noproxy '*' -fsS http://127.0.0.1:6080/vnc.html >/dev/null",
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if probe.returncode == 0:
                ready = True
                break
            time.sleep(1)
        if not ready:
            logs = subprocess.run(
                ["podman", "logs", container_id], capture_output=True, text=True, timeout=30
            )
            raise AssertionError(
                f"Avalonia components did not become ready: {logs.stdout}{logs.stderr}"
            )

        if shutdown_mode == "signal":
            subprocess.run(
                ["podman", "stop", "--time", "10", container_id],
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
        else:
            kill_x11vnc = (
                "for f in /proc/[0-9]*/comm; do "
                '[ -r "$f" ] || continue; IFS= read -r cmd < "$f" || continue; '
                'if [ "$cmd" = x11vnc ]; then '
                'pid=${f#/proc/}; pid=${pid%/comm}; kill -TERM "$pid"; exit $?; '
                "fi; done; exit 1"
            )
            subprocess.run(
                ["podman", "exec", container_id, "sh", "-c", kill_x11vnc],
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            for _ in range(STARTUP_TIMEOUT):
                state = subprocess.run(
                    ["podman", "inspect", "--format", "{{.State.Running}}", container_id],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=30,
                )
                if state.stdout.strip() != "true":
                    break
                time.sleep(1)

        state = subprocess.run(
            [
                "podman",
                "inspect",
                "--format",
                "{{.State.Status}} {{.State.ExitCode}}",
                container_id,
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        assert state.stdout.strip() == f"exited {expected_exit}"
        logs = subprocess.run(
            ["podman", "logs", container_id],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        if expected_log:
            assert expected_log in logs.stdout + logs.stderr
    finally:
        if container_id is not None:
            subprocess.run(
                ["podman", "rm", "-f", container_id],
                capture_output=True,
                text=True,
                timeout=30,
            )
