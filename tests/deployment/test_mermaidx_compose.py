import ast
import importlib.util
import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_renderer_compose_has_no_other_mounts_or_networks():
    compose = yaml.safe_load((ROOT / "deploy/docker/compose.yaml").read_text())
    renderer = compose["services"]["mermaidx-renderer"]
    assert renderer["user"] == "10001:1000"
    assert renderer["network_mode"] == "none"
    assert renderer["read_only"] is True
    assert renderer["cap_drop"] == ["ALL"]
    assert "cap_add" not in renderer
    assert renderer["pids_limit"] == 32
    assert renderer["mem_limit"] == "512m"
    assert renderer["cpus"] == 1.0
    assert renderer["volumes"] == ["mermaid-socket:/run/mermaid"]
    assert not renderer.get("ports")
    assert not renderer.get("networks")
    assert "no-new-privileges:true" in renderer["security_opt"]
    assert "seccomp=./mermaidx-renderer/seccomp-unix.json" in renderer["security_opt"]
    assert "MERMAIDX_SECCOMP_PROFILE" not in (ROOT / "deploy/docker/compose.yaml").read_text()
    api = compose["services"]["api"]
    assert api["user"] == "1000:1000"
    assert "mermaid-socket:/run/mermaid:ro" in api["volumes"]
    assert "mermaidx-renderer" not in api["depends_on"]
    assert "mermaid-volume-init" not in api["depends_on"]
    initializer = compose["services"]["mermaid-volume-init"]
    assert initializer["volumes"] == ["mermaid-socket:/run/mermaid"]
    assert initializer["network_mode"] == "none"


def test_managed_git_overlay_preserves_read_only_renderer_socket():
    class ComposeLoader(yaml.SafeLoader):
        pass

    ComposeLoader.add_constructor(
        "!override", lambda loader, node: loader.construct_sequence(node, deep=True)
    )
    path = ROOT / "deploy/docker/compose.git.yaml"
    compose = yaml.load(path.read_text(encoding="utf-8"), Loader=ComposeLoader)
    assert "mermaid-socket:/run/mermaid:ro" in compose["services"]["api"]["volumes"]


def test_hybrid_overlay_mounts_local_and_managed_repositories_read_only():
    class ComposeLoader(yaml.SafeLoader):
        pass

    ComposeLoader.add_constructor(
        "!override", lambda loader, node: loader.construct_sequence(node, deep=True)
    )
    path = ROOT / "deploy/docker/compose.hybrid.yaml"
    compose = yaml.load(path.read_text(encoding="utf-8"), Loader=ComposeLoader)
    for name in ("api", "mcp"):
        service = compose["services"][name]
        assert service["environment"]["LOCAL_REPOSITORY_ROOT"] == "/local-repository"
        assert service["environment"]["REPOSITORY_ROOT"] == "/managed-repositories"
        mounts = service["volumes"]
        assert mounts[0]["target"] == "/local-repository"
        assert mounts[0]["read_only"] is True
        assert mounts[1]["source"] == "repository-data"
        assert mounts[1]["target"] == "/managed-repositories"
        assert mounts[1]["read_only"] is True
    assert "mermaid-socket:/run/mermaid:ro" in compose["services"]["api"]["volumes"]
    assert "index-data:/data:ro" in compose["services"]["mcp"]["volumes"]


def test_seccomp_profile_preserves_default_deny_and_only_unix_sockets():
    path = ROOT / "deploy/docker/mermaidx-renderer/seccomp-unix.json"
    profile = json.loads(path.read_text())
    assert profile["defaultAction"] == "SCMP_ACT_ERRNO"
    assert profile["defaultErrnoRet"] != 0
    assert profile["architectures"] == ["SCMP_ARCH_X86_64"]
    assert "archMap" not in profile
    rules = [
        rule
        for rule in profile["syscalls"]
        if set(rule["names"]) & {"socket", "socketpair", "socketcall"}
    ]
    assert rules == [
        {
            "names": ["socket"],
            "action": "SCMP_ACT_ALLOW",
            "args": [{"index": 0, "value": 1, "op": "SCMP_CMP_EQ"}],
        }
    ]


def test_seccomp_generation_rejects_unknown_or_allowing_default():
    path = ROOT / "deploy/docker/mermaidx-renderer/prepare_seccomp.py"
    spec = importlib.util.spec_from_file_location("mermaidx_seccomp_setup", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with pytest.raises(ValueError):
        module.prepare_profile(b'{"defaultAction":"SCMP_ACT_ALLOW"}')


@pytest.mark.skipif(
    os.environ.get("MERMAIDX_COMPOSE_TESTS") != "1",
    reason="requires local Podman, existing API image and current renderer test build",
)
def test_actual_compose_authenticated_png_isolation_and_restart(monkeypatch):
    monkeypatch.setenv("MERMAIDX_SECCOMP_PROFILE", "unconfined")
    project = "mermaidx-compose-test-" + uuid.uuid4().hex[:12]
    directory = ROOT / ("." + project)
    directory.mkdir()
    path = directory / "compose.json"
    api_image = "localhost/" + project + "-api:local"
    renderer_image = os.environ["MERMAIDX_COMPOSE_RENDERER_IMAGE"]

    def run(*args, input=None, check=True, timeout=120):
        result = subprocess.run(
            ["podman", *args],
            cwd=ROOT,
            input=input,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if check and result.returncode:
            pytest.fail(result.stderr.decode(errors="replace")[-4000:])
        return result

    def compose(*args, **kwargs):
        return run(
            "compose",
            "-p",
            project,
            "-f",
            str(path),
            "--project-directory",
            str(ROOT / "deploy/docker"),
            *args,
            **kwargs,
        )

    try:
        dockerfile = (
            "FROM docker.io/library/repo-api:local\n"
            "COPY packages/python/src/rag_repo/api /app/packages/python/src/rag_repo/api\n"
            "COPY packages/python/src/rag_repo/core /app/packages/python/src/rag_repo/core\n"
        )
        dockerfile_path = directory / "Dockerfile"
        dockerfile_path.write_text(dockerfile, encoding="utf-8")
        run("build", "-f", str(dockerfile_path), "-t", api_image, ".", timeout=180)
        config = json.loads(
            run(
                "compose",
                "-f",
                str(ROOT / "deploy/docker/compose.yaml"),
                "config",
                "--format",
                "json",
            ).stdout
        )
        config["name"] = project
        config["services"] = {
            name: config["services"][name]
            for name in ("mermaid-volume-init", "mermaidx-renderer", "api")
        }
        config["volumes"] = {"mermaid-socket": {}}
        config.pop("networks", None)
        initializer = config["services"]["mermaid-volume-init"]
        initializer["image"] = api_image
        initializer.pop("build", None)
        renderer = config["services"]["mermaidx-renderer"]
        renderer["image"] = renderer_image
        renderer.pop("build", None)
        profile = ROOT / "deploy/docker/mermaidx-renderer/seccomp-unix.json"
        api = config["services"]["api"]
        api["image"] = api_image
        api.pop("build", None)
        api.pop("networks", None)
        api["network_mode"] = "none"
        assert api["user"] == "1000:1000"
        api["volumes"] = ["mermaid-socket:/run/mermaid:ro"]
        api["depends_on"] = {
            name: dependency
            for name, dependency in api["depends_on"].items()
            if name in config["services"]
        }
        api["environment"] = {"RAG_API_ALLOWED_HOSTS": "api,127.0.0.1"}
        fixture_source = (ROOT / "tests/python/api/test_api_contract.py").read_text()
        fixture_classes = "\n\n".join(
            ast.get_source_segment(fixture_source, node)
            for node in ast.parse(fixture_source).body
            if isinstance(node, ast.ClassDef) and node.name in {"FakeService", "FakeAnswerWorker"}
        )
        fixture = (
            "from threading import Event\nfrom types import SimpleNamespace\n"
            + fixture_classes
            + "\nclass Service(FakeService):\n"
            " def serialize_answer(self, prepared, result):\n"
            "  document=super().serialize_answer(prepared,result)\n"
            "  document['sources']=[{'path':'synthetic.py','start_line':1,"
            "'end_line':1,'content':'synthetic source evidence'}]\n"
            "  return document\n"
        )
        api["entrypoint"] = [
            "python",
            "-c",
            fixture + "\nimport uvicorn; from rag_repo.api.server import create_app; "
            "uvicorn.run(create_app(service=Service(), "
            "client_tokens={'synthetic-mermaidx-compose-client-token'}), "
            "host='127.0.0.1',port=8000,access_log=False)",
        ]
        api.pop("command", None)
        path.write_text(json.dumps(config), encoding="utf-8")
        compose("config", "--quiet")
        compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "60", timeout=120)
        client = """
import json,urllib.request
headers={'Authorization':'Bearer synthetic-mermaidx-compose-client-token'}
def post(path,body):
 request=urllib.request.Request('http://127.0.0.1:8000'+path,
  data=json.dumps(body).encode(),headers={**headers,'Content-Type':'application/json'})
 return urllib.request.urlopen(request,timeout=20)
with post('/v1/sessions',{}) as response: session=json.load(response)
headers.update({'X-Session-Id':session['session_id'],
 'X-Session-Credential':session['session_credential']})
with post('/v1/mermaid-renders',{'source':'graph TD\\nA[Compose]-->B[PNG]'}) as response:
 data=response.read()
 assert response.headers['Content-Type']=='image/png'
 assert data.startswith(b'\\x89PNG\\r\\n\\x1a\\n') and len(data)>100
 print('Authenticated API-to-renderer PNG:',len(data))
"""
        result = compose("exec", "-T", "api", "python", "-", input=client.encode())
        print(result.stdout.decode().strip())
        network_probe = """
import errno,os,socket,stat
from pathlib import Path
assert (os.getuid(),os.getgid())==(10001,1000)
for family in (socket.AF_INET,socket.AF_INET6):
 for kind in (socket.SOCK_STREAM,socket.SOCK_DGRAM):
  try: socket.socket(family,kind)
  except OSError as exc: assert exc.errno==errno.ENOSYS
  else: raise AssertionError('Network socket permitted')
 try: socket.socketpair(family,socket.SOCK_STREAM)
 except OSError as exc: assert exc.errno==errno.ENOSYS
 else: raise AssertionError('Network socketpair permitted')
try: socket.socketpair(socket.AF_UNIX)
except OSError as exc: assert exc.errno==errno.ENOSYS
else: raise AssertionError('Unix socketpair permitted')
assert os.statvfs('/').f_flag & os.ST_RDONLY
assert Path('/sys/fs/cgroup/memory.max').read_text().strip()=='536870912'
assert Path('/sys/fs/cgroup/pids.max').read_text().strip()=='32'
quota,period=Path('/sys/fs/cgroup/cpu.max').read_text().split()
assert int(quota)==int(period)
print('Unix-only seccomp and read-only root verified')
"""
        print(
            compose("exec", "-T", "mermaidx-renderer", "python", "-", input=network_probe.encode())
            .stdout.decode()
            .strip()
        )
        identifier = compose("ps", "-q", "mermaidx-renderer").stdout.decode().strip()
        inspection = json.loads(run("inspect", identifier).stdout)[0]
        mounts = inspection["Mounts"]
        assert len(mounts) == 1 and mounts[0]["Destination"] == "/run/mermaid"
        security = inspection["HostConfig"]["SecurityOpt"]
        policy = next(value.split("=", 1)[1] for value in security if value.startswith("seccomp="))
        assert json.loads(policy) == json.loads(profile.read_text())
        assert inspection["HostConfig"]["ReadonlyRootfs"] is True
        assert inspection["HostConfig"]["Memory"] == 512 * 1024 * 1024
        assert inspection["HostConfig"]["PidsLimit"] == 32
        assert inspection["HostConfig"]["NetworkMode"] == "none"
        print("Compose supplied inline seccomp from default relative host path:", profile)
        inode_code = "import os; print(os.stat('/run/mermaid/renderer.sock').st_ino)"
        before = compose("exec", "-T", "api", "python", "-c", inode_code).stdout
        # Provisioning an already active volume must preserve all metadata/content.
        compose("run", "--rm", "--no-deps", "mermaid-volume-init")
        assert compose("exec", "-T", "api", "python", "-c", inode_code).stdout == before
        active = compose("run", "--rm", "--no-deps", "mermaidx-renderer", check=False)
        assert active.returncode != 0
        assert b"active; endpoint preserved" in active.stderr
        assert compose("exec", "-T", "api", "python", "-c", inode_code).stdout == before
        marker = (
            "from pathlib import Path; p=Path('/run/mermaid/unexpected'); "
            "p.write_bytes(b'synthetic-preserved-content'); print(p.stat())"
        )
        marked = compose("exec", "-T", "mermaidx-renderer", "python", "-c", marker).stdout
        refused = compose("run", "--rm", "--no-deps", "mermaid-volume-init", check=False)
        assert refused.returncode != 0
        preserved = (
            "from pathlib import Path; p=Path('/run/mermaid/unexpected'); "
            "print(p.stat()); assert p.read_bytes()==b'synthetic-preserved-content'; p.unlink()"
        )
        assert (
            compose("exec", "-T", "mermaidx-renderer", "python", "-c", preserved).stdout == marked
        )
        unauthorized = (
            "import socket; s=socket.socket(socket.AF_UNIX); "
            "s.connect('/run/mermaid/renderer.sock'); assert s.recv(4)==b''"
        )
        compose("exec", "-T", "mermaidx-renderer", "python", "-c", unauthorized)
        compose("kill", "-s", "SIGKILL", "mermaidx-renderer")
        compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "60", "mermaidx-renderer")
        print(
            compose("exec", "-T", "api", "python", "-", input=client.encode())
            .stdout.decode()
            .strip()
        )
        compose("restart", "mermaidx-renderer")
        for _ in range(30):
            result = compose("exec", "-T", "api", "python", "-", input=client.encode(), check=False)
            if result.returncode == 0:
                break
            time.sleep(0.2)
        assert result.returncode == 0
        print("Active socket preservation, SIGKILL recovery and graceful restart verified")
        compose("exec", "-T", "mermaidx-renderer", "python", "-c", marker)
        compose("stop", "api")
        compose("kill", "-s", "SIGKILL", "mermaidx-renderer")
        failed_start = compose(
            "up",
            "-d",
            "--no-build",
            "--wait",
            "--wait-timeout",
            "10",
            "api",
            "mermaidx-renderer",
            check=False,
        )
        assert failed_start.returncode != 0
        available_client = (
            client[: client.index("with post('/v1/mermaid-renders'")]
            + """
import time,urllib.error
with urllib.request.urlopen('http://127.0.0.1:8000/v1/health') as response:
 assert response.status==200
request=urllib.request.Request('http://127.0.0.1:8000/v1/repositories',headers=headers)
with urllib.request.urlopen(request) as response:
 assert json.load(response)['repositories'][0]['id']=='repository-one'
try: post('/v1/mermaid-renders',{'source':'graph TD\\nA-->B'})
except urllib.error.HTTPError as exc:
 assert exc.code==503 and json.load(exc)['error']['code']=='renderer_unavailable'
else: raise AssertionError('Failed renderer returned success')
headers['Idempotency-Key']='source-with-renderer-down'
with post('/v1/answer-jobs',{'question':'Show source','repository_scope':'repository-one',
 'model':'qwen2.5-coder:latest','method':'Semantic'}) as response:
 job_id=json.load(response)['id']
for _ in range(100):
 request=urllib.request.Request('http://127.0.0.1:8000/v1/jobs/'+job_id,headers=headers)
 with urllib.request.urlopen(request) as response: job=json.load(response)
 if job['state'] not in ('running','cancelling'): break
 time.sleep(0.05)
assert job['state']=='success',job
assert job['result']['sources'][0]['content']=='synthetic source evidence'
print('Fresh API startup, authenticated source result and Mermaid 503 with renderer failed')
"""
        )
        print(
            compose("exec", "-T", "api", "python", "-", input=available_client.encode())
            .stdout.decode()
            .strip()
        )
    finally:
        if path.exists():
            compose("down", "--volumes", "--remove-orphans", check=False)
        run("image", "rm", api_image, check=False)
        shutil.rmtree(directory)
