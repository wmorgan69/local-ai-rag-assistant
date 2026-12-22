"""Rehearse MCP search using the running app's data, mounted read-only.

No repository copy, index build, Copilot submission or video recording occurs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

DEMO_QUERY = "What UI frameworks are used?"
SERVER_NAME = "showcaseRepository"
DEMO_PROMPT = (
    f"Use only the {SERVER_NAME} MCP tools list_repositories and search_repositories. "
    f'Search for "{DEMO_QUERY}" using semantic search. '
    "Report only claims supported by returned source excerpts, with repository-relative "
    "paths and line ranges. Do not read files, run commands, browse, edit, or use other "
    "tools. If the server is unavailable or evidence is insufficient, say so."
)
ENVIRONMENT_KEYS = (
    "REPOSITORY_ROOT",
    "REPOSITORY_LABEL",
    "REPOSITORY_URL",
    "REPOSITORY_URLS",
    "INDEX_DIR",
    "EMBEDDING_MODEL",
)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Search the running app's repository/index read-only with a real MCP "
            "Python SDK stdio client. No video is recorded."
        )
    )
    parser.add_argument("--runtime", choices=("podman", "docker"), default="podman")
    parser.add_argument("--container", default="repo-rag-streamlit-1")
    parser.add_argument(
        "--project",
        default="repo-rag",
        help="Approved Compose project owning the three data volumes.",
    )
    parser.add_argument("--image", default="repo-mcp:local")
    parser.add_argument(
        "--repository-url",
        required=True,
        help="Exact REPOSITORY_URL of the public repository you own and approve for this demo.",
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--vscode-config",
        type=Path,
        help="Optionally write a NEW .vscode/mcp.json outside this project after rehearsal.",
    )
    output.add_argument(
        "--vscode-workspace",
        type=Path,
        help="Create a NEW .code-workspace launcher and sibling MCP folder, e.g. in Documents.",
    )
    output.add_argument(
        "--browser-tool",
        choices=("list_repositories", "search_repositories"),
        help="Emit only the selected real tool's JSON for the automated browser recorder.",
    )
    output.add_argument(
        "--browser-image",
        action="store_true",
        help="Validate the live app and emit the immutable image ID for one browser recording.",
    )
    return parser.parse_args()


def _server_configuration(
    runtime: str, image: str, approved_url: str, inspected: dict, project: str = "repo-rag"
) -> dict:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Resolve the trusted local MCP image to its immutable ID first.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", project):
        raise ValueError("Choose a valid Compose project name.")
    if not inspected.get("State", {}).get("Running"):
        raise RuntimeError(
            "The app container is not running; start it through its normal workflow."
        )
    environment = dict(entry.split("=", 1) for entry in inspected["Config"]["Env"] if "=" in entry)
    if (
        not approved_url.startswith("https://github.com/")
        or environment.get("REPOSITORY_URL") != approved_url
        or environment.get("REPOSITORY_URLS")
    ):
        raise ValueError("Approve the app's exact single public GitHub REPOSITORY_URL.")
    if (
        environment.get("REPOSITORY_ROOT") != "/repository"
        or environment.get("INDEX_DIR") != "/data/git-index"
    ):
        raise ValueError("This demo requires the managed-Git app layout; no data was changed.")
    mounts = inspected["Mounts"]
    expected_volumes = {
        "/repository": f"{project}_repository-data",
        "/data": f"{project}_index-data",
        "/models": f"{project}_embedding-models",
    }
    if (
        len(mounts) != 3
        or {mount["Destination"] for mount in mounts} != set(expected_volumes)
        or any(mount["Type"] != "volume" for mount in mounts)
        or any(mount.get("Name") != expected_volumes[mount["Destination"]] for mount in mounts)
    ):
        raise ValueError(
            "Expected only the three named data volumes of the approved Compose project."
        )
    args = [
        "run",
        "--interactive",
        "--rm",
        "--pull=never",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--tmpfs",
        "/tmp:rw,noexec,nosuid,size=64m",
    ]
    for target, name in expected_volumes.items():
        args.extend(("--volume", f"{name}:{target}:ro"))
    for key in ENVIRONMENT_KEYS:
        if key in environment:
            args.extend(("--env", f"{key}={environment[key]}"))
    for setting in (
        "HF_HOME=/tmp/huggingface",
        "HF_HUB_CACHE=/models/huggingface/hub",
        "HF_HUB_OFFLINE=1",
        "TRANSFORMERS_OFFLINE=1",
    ):
        args.extend(("--env", setting))
    args.extend(("--entrypoint", "python", image, "-m", "rag_repo.mcp.server"))
    return {"type": "stdio", "command": runtime, "args": args}


def _write_configuration(destination: Path, configuration: dict) -> None:
    project = Path(__file__).resolve().parents[3]
    destination = destination.resolve()
    if destination.is_relative_to(project) or destination.name != "mcp.json":
        raise ValueError("Choose a new mcp.json outside the application checkout.")
    with destination.open("x", encoding="utf-8") as output:
        json.dump({"servers": {SERVER_NAME: configuration}}, output, indent=2)
        output.write("\n")


def _write_workspace(destination: Path, configuration: dict) -> None:
    project = Path(__file__).resolve().parents[3]
    destination = destination.resolve()
    if destination.is_relative_to(project) or destination.suffix != ".code-workspace":
        raise ValueError("Choose a new .code-workspace file outside the application checkout.")
    folder = destination.with_suffix("")
    if destination.exists() or folder.exists() or folder.is_symlink():
        raise FileExistsError(
            "Choose a new workspace name; the launcher or its folder already exists."
        )
    folder.mkdir()
    config_directory = folder / ".vscode"
    config_directory.mkdir()
    _write_configuration(config_directory / "mcp.json", configuration)
    workspace = {
        "folders": [{"name": "MCP Live Search", "path": folder.name}],
        "settings": {
            "chat.fontSize": 22,
            "chat.editor.fontSize": 19,
            "window.zoomLevel": 1,
        },
    }
    with destination.open("x", encoding="utf-8") as output:
        json.dump(workspace, output, indent=2)
        output.write("\n")


async def _run_client(configuration: dict, browser_tool: str | None = None) -> None:
    parameters = StdioServerParameters(command=configuration["command"], args=configuration["args"])
    async with stdio_client(parameters, errlog=sys.stderr) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            if {tool.name for tool in tools.tools} != {
                "list_repositories",
                "search_repositories",
            } or not all(
                tool.annotations and tool.annotations.readOnlyHint for tool in tools.tools
            ):
                raise RuntimeError("Expected exactly the two read-only MCP tools.")
            listed = await session.call_tool("list_repositories", {})
            if listed.isError:
                raise RuntimeError(f"MCP discovery failed: {listed.content}")
            if browser_tool is None:
                print("\nlist_repositories:\n", json.dumps(listed.structuredContent, indent=2))
            payload = listed.structuredContent
            records = payload.get("repositories") if isinstance(payload, dict) else None
            if (
                not isinstance(records, list)
                or len(records) != 1
                or records[0].get("availability") != "available"
                or records[0].get("index_status") != "current"
            ):
                raise RuntimeError("Expected one available repository with a current index.")
            if browser_tool == "list_repositories":
                print(json.dumps(payload))
                return
            result = await session.call_tool(
                "search_repositories",
                {
                    "query": DEMO_QUERY,
                    "repository_id": records[0]["repository_id"],
                    "method": "semantic",
                },
            )
            if result.isError:
                raise RuntimeError(f"MCP search failed: {result.content}")
            if browser_tool is None:
                print("\nsearch_repositories:\n", json.dumps(result.structuredContent, indent=2))
            payload = result.structuredContent
            if not isinstance(payload, dict) or payload.get("method") != "semantic":
                raise RuntimeError("Search did not return the requested semantic method.")
            sources = payload.get("sources") if isinstance(payload, dict) else None
            if not isinstance(sources, list) or not sources:
                raise RuntimeError(
                    "Search returned no source evidence; do not record a success demo."
                )
            for source in sources:
                start, end = source.get("start_line"), source.get("end_line")
                if (
                    not source.get("path")
                    or not source.get("excerpt")
                    or type(start) is not int
                    or type(end) is not int
                    or not 1 <= start <= end
                ):
                    raise RuntimeError("Search returned evidence without a valid citation.")
            if browser_tool:
                print(json.dumps(payload))
            else:
                print("\nRehearsal passed: inspect relevance and source lines before recording.")
                print(
                    "No answer was generated. Search results do not prove an exhaustive inventory."
                )


def _inspect(runtime: str, kind: str, name: str) -> dict:
    try:
        result = subprocess.run(
            [runtime, "inspect", "--type", kind, name],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"Unable to inspect {kind}: {error.stderr.strip()}") from error
    return json.loads(result.stdout)[0]


async def _run_browser_client(configuration: dict, tool: str) -> None:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()

    def cancel_on_request() -> None:
        if sys.stdin.readline().strip() == "cancel":
            loop.call_soon_threadsafe(task.cancel)

    threading.Thread(target=cancel_on_request, daemon=True).start()
    async with asyncio.timeout(35):
        await _run_client(configuration, tool)


def main() -> None:
    args = _arguments()
    runtime = shutil.which(args.runtime)
    if runtime is None:
        raise RuntimeError(f"{args.runtime} is not available on PATH.")
    inspected = _inspect(runtime, "container", args.container)
    image = _inspect(runtime, "image", args.image)["Id"]
    image = f"sha256:{image.removeprefix('sha256:')}"
    configuration = _server_configuration(
        runtime, image, args.repository_url, inspected, args.project
    )
    if args.browser_image:
        print(image)
        return
    if not args.browser_tool:
        print("Using the running app's volumes read-only; no copying, indexing or app changes.")
    if args.browser_tool:
        asyncio.run(_run_browser_client(configuration, args.browser_tool))
        return
    asyncio.run(_run_client(configuration))
    if args.vscode_config:
        _write_configuration(args.vscode_config, configuration)
        print(f"\nVS Code configuration written to {args.vscode_config}")
    if args.vscode_workspace:
        _write_workspace(args.vscode_workspace, configuration)
        print(f"\nOpen this workspace in VS Code: {args.vscode_workspace.resolve()}")
        print("Review workspace trust and MCP server approvals yourself; none were bypassed.")
    print("\nPrepare this prompt in VS Code; send it only during recording:\n")
    print(DEMO_PROMPT)


if __name__ == "__main__":
    main()
