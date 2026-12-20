"""Opt-in Podman checks using only uniquely named synthetic volumes and a cached base."""

import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("RAG_RUN_VOLUME_CONTAINER_TESTS") != "1",
    reason="Set RAG_RUN_VOLUME_CONTAINER_TESTS=1 for isolated Podman volume checks.",
)


def test_native_fresh_and_existing_volume_security(tmp_path):
    prefix = "rag-volume-check-" + uuid.uuid4().hex[:12]
    image = "localhost/" + prefix
    names = [prefix + "-" + name for name in ("data", "models", "source", "api", "app")]

    def command(*args, check=True):
        return subprocess.run(
            ["podman", *args], capture_output=True, text=True, check=check, timeout=120
        )

    source = Path(__file__).resolve().parents[2] / "packages/python/src/rag_repo/api"
    package = tmp_path / "rag_repo" / "api"
    package.mkdir(parents=True)
    shutil.copyfile(source.parent / "__init__.py", package.parent / "__init__.py")
    for name in ("auth.py", "volume_init.py", "__init__.py"):
        shutil.copyfile(source / name, package / name)
    (tmp_path / "Dockerfile").write_text(
        "FROM docker.io/library/python:3.11.11-slim-bookworm\n"
        "ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1\n"
        "COPY rag_repo /app/rag_repo\n",
        encoding="ascii",
    )
    mounts = []
    for name, destination in zip(
        names,
        ("/data", "/models", "/source", "/run/api-secrets", "/run/streamlit-secrets"),
        strict=True,
    ):
        mounts += ["-v", name + ":" + destination]

    def run(code=None):
        args = [
            "run",
            "--rm",
            "--pull=never",
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--cap-add=CHOWN",
            "--cap-add=DAC_OVERRIDE",
            "--cap-add=FOWNER",
            "--cap-add=SETUID",
            "--cap-add=SETGID",
            *mounts,
            image,
            "python",
        ]
        return command(
            *args, *(["-c", code] if code else ["-m", "rag_repo.api.volume_init"]), check=False
        )

    try:
        command("build", "--pull=never", "-t", image, str(tmp_path))
        for name in names:
            command("volume", "create", name)
        assert (
            run(
                "import os,pathlib; p=pathlib.Path('/source'); p.chmod(0o700); "
                "[(p/n).write_text('synthetic') "
                "for n in ('api_tokens.json','streamlit_api_token')]; "
                "[(p/n).chmod(0o600) "
                "for n in ('api_tokens.json','streamlit_api_token')]"
            ).returncode
            == 0
        )
        fresh = run(
            "from rag_repo.api.volume_init import main; import os,pathlib; main(); "
            "os.setgroups([]); os.setgid(1000); os.setuid(1000); "
            "pathlib.Path('/data/fresh').write_bytes(b'fresh-data'); "
            "pathlib.Path('/models/fresh').write_bytes(b'fresh-model')"
        )
        assert fresh.returncode == 0, fresh.stderr
        permissions = run(
            "import os,stat; "
            "print([(p,os.stat(p).st_uid,oct(stat.S_IMODE(os.stat(p).st_mode))) "
            "for p in ('/data','/models','/run/api-secrets/api_tokens.json',"
            "'/run/streamlit-secrets/streamlit_api_token')]); "
            "assert os.stat('/data').st_uid == os.stat('/models').st_uid == 1000; "
            "p='/run/api-secrets/api_tokens.json'; "
            "assert os.stat(p).st_uid == 1000; "
            "assert stat.S_IMODE(os.stat(p).st_mode) == 0o600; "
            "q='/run/streamlit-secrets/streamlit_api_token'; "
            "assert os.stat(q).st_uid == 1000; "
            "assert stat.S_IMODE(os.stat(q).st_mode) == 0o600; "
            "assert all(os.stat(d).st_uid == os.stat(d).st_gid == 1000 "
            "and stat.S_IMODE(os.stat(d).st_mode) == 0o700 "
            "for d in ('/run/api-secrets','/run/streamlit-secrets'))"
        )
        assert permissions.returncode == 0, permissions.stdout + permissions.stderr
        credentials_snapshot = (
            "import hashlib,pathlib; "
            "print([hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() "
            "for p in ('/run/api-secrets/api_tokens.json',"
            "'/run/streamlit-secrets/streamlit_api_token')])"
        )
        before_credentials = run(credentials_snapshot).stdout
        assert run().returncode == 0
        assert run(credentials_snapshot).stdout == before_credentials
        token_mode = (
            "import os; os.setgroups([]); os.setgid(1000); os.setuid(1000); "
            "os.chmod('/run/streamlit-secrets/streamlit_api_token',{})"
        )
        assert run(token_mode.format("0o644")).returncode == 0
        assert run().returncode != 0
        assert run(credentials_snapshot).stdout == before_credentials
        assert run(token_mode.format("0o600")).returncode == 0
        assert run().returncode == 0

        # Populate the already-created volume in a separate container before restarting init.
        assert (
            run(
                "import os,pathlib; p=pathlib.Path('/data/old'); p.mkdir(); "
                "(p/'marker').write_bytes(b'preserve'); p.chmod(0o700); "
                "os.chown(p,0,0)"
            ).returncode
            == 0
        )
        snapshot = (
            "import os,pathlib; p=pathlib.Path('/data/old'); "
            "s=p.stat(); f=(p/'marker').stat(); "
            "print((s.st_uid,s.st_gid,s.st_mode,s.st_mtime_ns,"
            "f.st_uid,f.st_gid,f.st_mode,f.st_mtime_ns,(p/'marker').read_bytes()))"
        )
        before = run(snapshot).stdout
        incompatible = run()
        assert incompatible.returncode != 0
        assert "explicitly migrate" in incompatible.stderr
        assert run(snapshot).stdout == before

        # A model-cache file, not just its top-level directory, can block access.
        assert (
            run(
                "import os,pathlib; p=pathlib.Path('/data/old'); p.chmod(0o755); "
                "os.chown(p,1000,1000); os.chown(p/'marker',1000,1000); "
                "q=pathlib.Path('/models/old-model'); "
                "q.write_bytes(b'preserve-model'); q.chmod(0o600)"
            ).returncode
            == 0
        )
        model_snapshot = (
            "import pathlib; p=pathlib.Path('/models/old-model'); s=p.stat(); "
            "print((s.st_uid,s.st_gid,s.st_mode,s.st_mtime_ns,p.read_bytes()))"
        )
        before_model = run(model_snapshot).stdout
        assert run().returncode != 0
        assert run(model_snapshot).stdout == before_model
        assert run("import os; os.chown('/models/old-model',1000,1000)").returncode == 0
        assert run().returncode == 0

        # An exposed native source must fail even though the copied destination is private.
        read_source = (
            "from pathlib import Path; "
            "from rag_repo.api.volume_init import _read_source_credential; "
            "_read_source_credential(Path('/source/api_tokens.json'))"
        )
        assert run("import os; os.chmod('/source/api_tokens.json',0o644)").returncode == 0
        exposed = run(read_source)
        assert exposed.returncode != 0
        assert "Source credential file must be owner-only" in exposed.stderr
        assert run("import os; os.chmod('/source/api_tokens.json',0o600)").returncode == 0
        assert run(read_source).returncode == 0
        assert run("import os; os.chmod('/source',0o755)").returncode == 0
        exposed_directory = run(read_source)
        assert exposed_directory.returncode != 0
        assert "Source credential directory must be owner-only" in exposed_directory.stderr
        assert run("import os; os.chmod('/source',0o700)").returncode == 0
        assert (
            run(
                "import pathlib; p=pathlib.Path('/source/api_tokens.json'); "
                "p.rename('/source/original'); p.symlink_to('/source/original')"
            ).returncode
            == 0
        )
        assert run(read_source).returncode != 0
    finally:
        for name in names:
            command("volume", "rm", name, check=False)
        command("image", "rm", image, check=False)
