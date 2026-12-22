"""Opt-in synthetic offline Linux tests; never access application containers."""

import base64
import hashlib
import os
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

IMAGE = os.environ.get("MERMAIDX_RENDERER_IMAGE", "repo-mermaidx-renderer:local")
pytestmark = pytest.mark.skipif(
    os.environ.get("MERMAIDX_CONTAINER_TESTS") != "1",
    reason="requires locally built candidate and Podman",
)


def podman(*args, input=None, check=True):
    result = subprocess.run(
        ["podman", *args], input=input, capture_output=True, timeout=60, check=False
    )
    if check and result.returncode:
        pytest.fail(result.stderr.decode(errors="replace"))
    return result


def test_renderer_image_omits_unused_mount_utilities():
    packages = podman(
        "run",
        "--rm",
        "--pull=never",
        "--network",
        "none",
        "--read-only",
        "--entrypoint",
        "dpkg-query",
        IMAGE,
        "-W",
        "-f=${Package}\\n",
    )
    assert b"mount" not in packages.stdout.splitlines()
    result = podman(
        "run",
        "--rm",
        "--pull=never",
        "--network",
        "none",
        "--read-only",
        "--entrypoint",
        "sh",
        IMAGE,
        "-c",
        "test ! -e /usr/bin/mount && test ! -e /usr/bin/umount",
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


@pytest.fixture(scope="module")
def seccomp_profile():
    source = (
        Path(__file__).resolve().parents[3] / "deploy/docker/mermaidx-renderer/seccomp-unix.json"
    )
    if sys.platform != "win32":
        yield str(source)
        return
    target = "/root/mermaidx-test-profile-" + uuid.uuid4().hex + ".json"

    def remote(script, input=None):
        encoded = base64.b64encode(script.encode()).decode()
        command = "python3 -c " + shlex.quote(f"exec(__import__('base64').b64decode({encoded!r}))")
        return podman("machine", "ssh", command, input=input)

    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    remote(
        "import hashlib,pathlib,sys; data=sys.stdin.buffer.read(); "
        f"assert hashlib.sha256(data).hexdigest()=={digest!r}; p=pathlib.Path({target!r}); "
        "f=p.open('xb'); f.write(data); f.close(); p.chmod(0o600)",
        input=raw,
    )
    try:
        yield target
    finally:
        remote(f"import pathlib; pathlib.Path({target!r}).unlink()")


@pytest.fixture(scope="module")
def service(seccomp_profile):
    name = "mermaidx-test-" + uuid.uuid4().hex
    try:
        podman("volume", "create", name)
        # Deployment-only initializer; the service itself never runs as root.
        podman(
            "run",
            "--rm",
            "--network",
            "none",
            "--user",
            "0:0",
            "--cap-drop",
            "ALL",
            "--cap-add",
            "CHOWN",
            "--security-opt",
            "no-new-privileges",
            "--security-opt",
            "seccomp=" + seccomp_profile,
            "-v",
            name + ":/run/mermaid:rw,noexec,nosuid,nodev",
            "--entrypoint",
            "sh",
            IMAGE,
            "-c",
            "chown 0:0 /run/mermaid && chmod 0710 /run/mermaid && chown 10001:1000 /run/mermaid",
        )
        podman(
            "run",
            "-d",
            "--name",
            name,
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--security-opt",
            "seccomp=" + seccomp_profile,
            "--pids-limit",
            "32",
            "--memory",
            "512m",
            "--cpus",
            "1",
            "-v",
            name + ":/run/mermaid:rw,noexec,nosuid,nodev",
            IMAGE,
        )
        for _ in range(40):
            result = podman("exec", name, "test", "-S", "/run/mermaid/renderer.sock", check=False)
            if result.returncode == 0:
                break
            time.sleep(0.1)
        else:
            pytest.fail(podman("logs", name).stdout.decode())
        yield name
    finally:
        podman("stop", "--time", "2", name, check=False)
        podman("rm", "-f", name, check=False)
        podman("volume", "rm", name, check=False)


CLIENT = """
import socket,struct,sys
s=socket.socket(socket.AF_UNIX); s.settimeout(15)
s.connect('/run/mermaid/renderer.sock')
pid,uid,gid=struct.unpack('3i',s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
assert (uid,gid)==(10001,1000)
source=sys.stdin.buffer.read()
s.sendall(struct.pack('>I',len(source))+source)
def exact(n):
 out=b''
 while len(out)<n:
  block=s.recv(n-len(out))
  if not block: raise RuntimeError('unexpected EOF')
  out+=block
 return out
n=struct.unpack('>I',exact(4))[0]
sys.stdout.buffer.write(exact(n))
"""


@pytest.mark.parametrize(
    "source",
    [
        b"graph TD\nA[Start]-->B[End]",
        b"sequenceDiagram\nAlice->>Bob: Hello",
        b"classDiagram\nclass A",
        b"stateDiagram-v2\n[*] --> A",
        b"erDiagram\nA ||--o{ B : has",
    ],
)
def test_real_png_and_authenticated_socket(service, source):
    result = podman(
        "exec", "-i", "--user", "1000:1000", service, "python", "-c", CLIENT, input=source
    )
    assert result.stdout.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(result.stdout) <= 4 * 1024 * 1024


def test_shared_api_socket_client_against_real_renderer(service):
    client = (
        Path(__file__).resolve().parents[3]
        / "packages"
        / "python"
        / "src"
        / "rag_repo"
        / "api"
        / "mermaid.py"
    ).read_text(encoding="utf-8")
    script = (
        client
        + "\nimport sys\nsys.path.insert(0,'/opt/renderer')\nimport server\n"
        + "with asyncio.Runner(loop_factory=server.PipeSelectorEventLoop) as runner:\n"
        + " sys.stdout.buffer.write(runner.run("
        + "render_mermaid_png('graph TD\\nA[Start]-->B[End]')))\n"
    )
    result = podman(
        "exec", "-i", "--user", "1000:1000", service, "python", "-I", "-", input=script.encode()
    )
    assert result.stdout.startswith(b"\x89PNG\r\n\x1a\n")


@pytest.mark.parametrize(
    "source",
    [
        b"",
        b"\xff",
        b"a" * 4097,
        "é".encode() * 2049,
        b"not a diagram",
        b'graph TD\nA@{ img: "relative.png" }',
        b'%%{init: {"securityLevel":"loose"}}%%\ngraph TD\nA-->B',
    ],
)
def test_real_rejection_without_source_logs(service, source):
    result = podman(
        "exec", "-i", "--user", "1000:1000", service, "python", "-c", CLIENT, input=source
    )
    assert result.stdout == b""
    assert podman("logs", service).stdout == b""
    assert podman("logs", service).stderr == b""


def test_unauthorized_peer_and_socket_identity(service):
    result = podman(
        "exec",
        "--user",
        "10001:1000",
        service,
        "python",
        "-c",
        "import socket; s=socket.socket(socket.AF_UNIX); "
        "s.connect('/run/mermaid/renderer.sock'); assert s.recv(4)==b''",
    )
    assert result.returncode == 0
    result = podman(
        "exec",
        service,
        "python",
        "-c",
        "import os,stat; p=os.stat('/run/mermaid/renderer.sock'); "
        "assert (p.st_uid,p.st_gid,stat.S_IMODE(p.st_mode))==(10001,1000,0o660)",
    )
    assert result.returncode == 0


def test_runtime_omits_build_tools_and_includes_required_license(service):
    script = """
import importlib.util
from pathlib import Path
for module in ('pip', 'setuptools', 'wheel', 'packaging'):
    assert importlib.util.find_spec(module) is None, module
notice = Path('/opt/renderer/licenses/WEBENCODINGS-LICENSE.txt').read_text()
assert 'Copyright (c) 2012 by Simon Sapin.' in notice
assert 'Redistribution and use in source and binary forms' in notice
quickjs = Path('/opt/renderer/licenses/QUICKJS-NOTICES.txt').read_text(encoding='utf-8')
assert 'Fabrice Bellard' in quickjs and 'Unicode, Inc.' in quickjs
"""
    result = podman("exec", "-i", service, "python", "-I", "-", input=script.encode())
    assert result.returncode == 0


def test_linux_child_timeout_cancellation_and_resource_gate(service):
    script = """
import asyncio,sys
sys.path.insert(0,'/opt/renderer')
import server,worker,svg_hush
async def check():
 assert await server.run_worker(b'x',command=[sys.executable,'-c',
     'import time;time.sleep(60)'],timeout=0.1)==b''
 assert await server.run_worker(b'x',command=[sys.executable,'-c',
     "import sys;sys.stdout.buffer.write(b'x'*5000000)"])==b''
 task=asyncio.create_task(server.run_worker(b'x',command=[sys.executable,'-c',
     'import time;time.sleep(60)']))
 await asyncio.sleep(0.2)
 task.cancel()
 try: await task
 except asyncio.CancelledError: pass
 else: raise AssertionError('cancellation swallowed')
 assert len(open('/proc/self/task/'+str(__import__('os').getpid())+'/children').read())==0
with asyncio.Runner(loop_factory=server.PipeSelectorEventLoop) as runner:
 runner.run(check())
svg='<svg xmlns="http://www.w3.org/2000/svg"><image href="relative.png"/></svg>'
clean=svg_hush.sanitize(svg,data_url_types=())
try: worker.validate_svg(clean)
except ValueError: pass
else: raise AssertionError('relative resource accepted')
"""
    result = podman("exec", "-i", service, "python", "-", input=script.encode())
    assert result.stdout == b""


def test_pipe_loop_wakes_for_threads_and_signals_without_leaking_fds(service):
    script = """
import asyncio,os,signal,sys,threading,time
sys.path.insert(0,'/opt/renderer')
import server
before=set(os.listdir('/proc/self/fd'))
async def check():
 loop=asyncio.get_running_loop()
 ready=asyncio.Event()
 thread=threading.Thread(target=lambda: (time.sleep(0.05),loop.call_soon_threadsafe(ready.set)))
 thread.start()
 await asyncio.wait_for(ready.wait(),1)
 thread.join()
 ready.clear()
 loop.add_signal_handler(signal.SIGUSR1,ready.set)
 os.kill(os.getpid(),signal.SIGUSR1)
 await asyncio.wait_for(ready.wait(),1)
 loop.remove_signal_handler(signal.SIGUSR1)
with asyncio.Runner(loop_factory=server.PipeSelectorEventLoop) as runner:
 runner.run(check())
assert set(os.listdir('/proc/self/fd'))==before
"""
    result = podman("exec", "-i", service, "python", "-I", "-", input=script.encode())
    assert result.stdout == b""


def test_restored_policy_denies_every_socketpair_family(service):
    script = """
import errno,socket
for family in (socket.AF_UNIX,socket.AF_INET,socket.AF_INET6):
 for kind in (socket.SOCK_STREAM,socket.SOCK_DGRAM):
  try: socket.socketpair(family,kind)
  except OSError as exc: assert exc.errno==errno.ENOSYS
  else: raise AssertionError('socketpair allowed')
"""
    result = podman("exec", "-i", service, "python", "-I", "-", input=script.encode())
    assert result.stdout == b""


def test_service_shutdown_cleans_socket(service):
    podman("stop", "--time", "3", service)
    assert podman("inspect", "--format", "{{.State.ExitCode}}", service).stdout.strip() == b"0"
    podman(
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "-v",
        service + ":/run/mermaid:ro",
        "--entrypoint",
        "python",
        IMAGE,
        "-c",
        "import os; assert not os.path.lexists('/run/mermaid/renderer.sock')",
    )


def test_missing_restrictions_prevents_startup():
    result = podman("run", "--rm", "--network", "none", IMAGE, check=False)
    assert result.returncode == 1
    assert b"unverifiable service conditions" in result.stderr
