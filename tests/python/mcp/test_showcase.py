import asyncio
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
SHOWCASE_SCRIPT = ROOT / "docs" / "videos" / "mcp" / "run-mcp-showcase.py"
PUBLIC_URL = "https://github.com/example/public-repo.git"
IMAGE_ID = "sha256:" + "b" * 64


@pytest.fixture
def showcase():
    spec = importlib.util.spec_from_file_location("mcp_showcase", SHOWCASE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def inspected():
    return {
        "Id": "a" * 64,
        "State": {"Running": True},
        "Config": {
            "Env": [
                f"REPOSITORY_URL={PUBLIC_URL}",
                "REPOSITORY_ROOT=/repository",
                "INDEX_DIR=/data/git-index",
                "EMBEDDING_MODEL=cached-model",
                "SECRET_TOKEN=must-not-be-forwarded",
                "OLLAMA_URL=http://ollama:11434",
            ]
        },
        "Mounts": [
            {"Destination": target, "Type": "volume", "Name": f"repo-rag_{name}"}
            for target, name in (
                ("/repository", "repository-data"),
                ("/data", "index-data"),
                ("/models", "embedding-models"),
            )
        ],
    }


def test_mcp_showcase_script_help_is_repeatable_and_truthful():
    result = subprocess.run(
        [sys.executable, str(SHOWCASE_SCRIPT), "--help"],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    help_text = " ".join(result.stdout.split())
    assert "real MCP Python SDK stdio client" in help_text
    assert "No video is recorded" in help_text
    assert "--repository-url" in help_text
    assert "--vscode-config" in help_text


def test_uses_live_read_only_volumes_and_writes_same_client_config(showcase, inspected, tmp_path):
    configuration = showcase._server_configuration("podman", IMAGE_ID, PUBLIC_URL, inspected)
    args = configuration["args"]
    assert "--volumes-from" not in args
    assert [args[index + 1] for index, value in enumerate(args) if value == "--volume"] == [
        "repo-rag_repository-data:/repository:ro",
        "repo-rag_index-data:/data:ro",
        "repo-rag_embedding-models:/models:ro",
    ]
    assert args[args.index("--network") + 1] == "none"
    assert "--read-only" in args
    assert "--pull=never" in args
    assert not any("SECRET_TOKEN" in arg or "OLLAMA_URL" in arg for arg in args)
    assert args[-4:] == ["python", IMAGE_ID, "-m", "rag_repo.mcp.server"]

    destination = tmp_path / "mcp.json"
    showcase._write_configuration(destination, configuration)
    assert json.loads(destination.read_text()) == {"servers": {"showcaseRepository": configuration}}
    with pytest.raises(FileExistsError):
        showcase._write_configuration(destination, {})
    assert json.loads(destination.read_text())["servers"]["showcaseRepository"] == configuration
    with pytest.raises(ValueError, match="outside"):
        showcase._write_configuration(ROOT / "mcp.json", configuration)


def test_workspace_launcher_creates_complete_visible_setup(showcase, inspected, tmp_path):
    configuration = showcase._server_configuration("podman", IMAGE_ID, PUBLIC_URL, inspected)
    destination = tmp_path / "MCP Live Demo.code-workspace"
    showcase._write_workspace(destination, configuration)
    workspace = json.loads(destination.read_text())
    folder = destination.parent / workspace["folders"][0]["path"]
    assert folder == tmp_path / "MCP Live Demo"
    assert json.loads((folder / ".vscode" / "mcp.json").read_text()) == {
        "servers": {"showcaseRepository": configuration}
    }
    with pytest.raises(FileExistsError):
        showcase._write_workspace(destination, {})
    assert json.loads((folder / ".vscode" / "mcp.json").read_text())["servers"] == {
        "showcaseRepository": configuration
    }


def test_workspace_launcher_refuses_existing_folder_and_application_checkout(showcase, tmp_path):
    folder = tmp_path / "existing"
    folder.mkdir()
    (folder / "keep.txt").write_text("unrelated work")
    with pytest.raises(FileExistsError):
        showcase._write_workspace(tmp_path / "existing.code-workspace", {})
    assert (folder / "keep.txt").read_text() == "unrelated work"
    assert not (folder / ".vscode").exists()
    with pytest.raises(ValueError, match="outside"):
        showcase._write_workspace(ROOT / "demo.code-workspace", {})


@pytest.mark.parametrize(
    "failure", ["stopped", "url", "multi", "layout", "extra-mount", "bind", "wrong-volume"]
)
def test_refuses_unapproved_or_unsupported_app_without_launching(showcase, inspected, failure):
    if failure == "stopped":
        inspected["State"]["Running"] = False
    elif failure == "url":
        inspected["Config"]["Env"][0] = "REPOSITORY_URL=https://github.com/other/repo.git"
    elif failure == "multi":
        inspected["Config"]["Env"].append(f"REPOSITORY_URLS={PUBLIC_URL}")
    elif failure == "layout":
        inspected["Config"]["Env"].append("INDEX_DIR=/data/other")
    elif failure == "extra-mount":
        inspected["Mounts"].append({"Destination": "/private", "Type": "volume"})
    elif failure == "bind":
        inspected["Mounts"][0]["Type"] = "bind"
    else:
        inspected["Mounts"][0]["Name"] = "unapproved_repository-data"
    with pytest.raises((ValueError, RuntimeError)):
        showcase._server_configuration("podman", IMAGE_ID, PUBLIC_URL, inspected)


def test_refuses_mutable_image_and_surfaces_inspection_error(showcase, inspected, monkeypatch):
    with pytest.raises(ValueError, match="immutable"):
        showcase._server_configuration("podman", "repo-mcp:local", PUBLIC_URL, inspected)

    def failed_inspect(*args, **kwargs):
        raise subprocess.CalledProcessError(125, args[0], stderr="no such container")

    monkeypatch.setattr(showcase.subprocess, "run", failed_inspect)
    with pytest.raises(RuntimeError, match="no such container"):
        showcase._inspect("podman", "container", "missing")


@pytest.mark.parametrize("failure", [None, "stale", "search-error", "empty", "citation", "method"])
@pytest.mark.parametrize("browser_tool", [None, "list_repositories", "search_repositories"])
def test_rehearsal_searches_exact_question_and_rejects_bad_evidence(
    showcase, monkeypatch, capsys, failure, browser_tool
):
    calls = []

    class Context:
        def __init__(self, value):
            self.value = value

        async def __aenter__(self):
            return self.value

        async def __aexit__(self, *args):
            return False

    class Session:
        async def initialize(self):
            pass

        async def list_tools(self):
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(name=name, annotations=SimpleNamespace(readOnlyHint=True))
                    for name in ("list_repositories", "search_repositories")
                ]
            )

        async def call_tool(self, name, arguments):
            calls.append((name, arguments))
            if name == "list_repositories":
                payload = {
                    "repositories": [
                        {
                            "repository_id": "opaque-id",
                            "availability": "available",
                            "index_status": "stale" if failure == "stale" else "current",
                        }
                    ]
                }
            else:
                payload = {
                    "method": "keyword" if failure == "method" else "semantic",
                    "sources": []
                    if failure == "empty"
                    else [
                        {
                            "path": "frontend.tsx",
                            "excerpt": "import React from 'react';",
                            "start_line": 0 if failure == "citation" else 1,
                            "end_line": 5,
                        }
                    ],
                }
            return SimpleNamespace(
                isError=name == "search_repositories" and failure == "search-error",
                structuredContent=payload,
                content="search failed",
            )

    monkeypatch.setattr(showcase, "stdio_client", lambda *a, **kw: Context((None, None)))
    monkeypatch.setattr(showcase, "ClientSession", lambda *a: Context(Session()))
    configuration = {"command": "podman", "args": []}
    if failure and (browser_tool != "list_repositories" or failure == "stale"):
        with pytest.raises(RuntimeError):
            asyncio.run(showcase._run_client(configuration, browser_tool))
    else:
        asyncio.run(showcase._run_client(configuration, browser_tool))
        if browser_tool:
            output = json.loads(capsys.readouterr().out)
            assert ("repositories" if browser_tool == "list_repositories" else "sources") in output
    if failure == "stale" or browser_tool == "list_repositories":
        assert len(calls) == 1
    else:
        assert calls[1] == (
            "search_repositories",
            {
                "query": "What UI frameworks are used?",
                "repository_id": "opaque-id",
                "method": "semantic",
            },
        )


@pytest.mark.parametrize("cancel", [True, False])
def test_browser_worker_cancellation_and_timeout_unwind_the_mcp_client(
    showcase, monkeypatch, cancel
):
    cleaned = []

    async def client(*args):
        try:
            await asyncio.sleep(60)
        finally:
            cleaned.append(True)

    monkeypatch.setattr(showcase, "_run_client", client)
    monkeypatch.setattr(showcase.sys, "stdin", io.StringIO("cancel\n" if cancel else ""))
    if not cancel:
        timeout = asyncio.timeout
        monkeypatch.setattr(showcase.asyncio, "timeout", lambda seconds: timeout(0.01))
    with pytest.raises(asyncio.CancelledError if cancel else TimeoutError):
        asyncio.run(showcase._run_browser_client({}, "search_repositories"))
    assert cleaned == [True]
