import asyncio
import os
import subprocess
import threading

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session
from rag_repo.core.chunking import Chunk
from rag_repo.core.indexing import build_index, index_directory, index_generation
from rag_repo.core.repository import Repository, discover_repositories
from rag_repo.core.retrieval import Source
from rag_repo.core.scanner import scan_repository
from rag_repo.mcp.server import MCPService, MCPSettings, create_server

MODEL = "test-model"


def settings(repository, index_root, *, repository_label="C:\\private\\repository.git"):
    return MCPSettings(
        repository_root=repository,
        index_root=index_root,
        embedding_model=MODEL,
        repository_label=repository_label,
    )


def prepare_index(repository, index_root, fake_embeddings):
    repositories = discover_repositories(repository)
    assert len(repositories) == 1
    item = repositories[0]
    directory = index_directory(index_root, item, legacy=True)
    build_index(scan_repository(repository), repository, directory, MODEL, fake_embeddings)
    return item, directory


def service(repository, index_root, fake_embeddings):
    return MCPService(
        settings(repository, index_root),
        embedding_factory=lambda model, **kwargs: fake_embeddings,
    )


def test_mcp_settings_load_local_repository_root_from_environment(tmp_path, monkeypatch):
    local = tmp_path / "local"
    monkeypatch.setenv("LOCAL_REPOSITORY_ROOT", str(local))

    assert MCPSettings.from_environment().local_repository_root == local


def run_search(instance, query, repository_id, method="semantic"):
    return asyncio.run(instance.search_repositories(query, repository_id, method))


def run_list(instance):
    return asyncio.run(instance.list_repositories())


def test_list_repositories_reports_missing_and_current_index(repository, tmp_path, fake_embeddings):
    index_root = tmp_path / "indexes"
    instance = service(repository, index_root, fake_embeddings)
    missing = run_list(instance)["repositories"][0]
    assert missing["index_status"] == "missing"
    assert missing["availability"] == "available"
    assert "private" not in missing["label"]
    assert missing["message"]
    assert not index_root.exists()

    _, _ = prepare_index(repository, index_root, fake_embeddings)
    current = run_list(instance)["repositories"][0]
    assert current["index_status"] == "current"
    assert current["repository_id"] == missing["repository_id"]
    assert current["label"] == "repository"


def test_list_repositories_reports_stale_and_safe_index_errors(
    repository, tmp_path, fake_embeddings
):
    index_root = tmp_path / "indexes"
    _, directory = prepare_index(repository, index_root, fake_embeddings)
    instance = service(repository, index_root, fake_embeddings)
    (repository / "README.md").write_text("changed source\n", encoding="utf-8")
    stale = run_list(instance)["repositories"][0]
    assert stale["index_status"] == "stale"
    assert "refresh" in stale["message"].casefold()

    # Restore the indexed file state for a separate unreadable-index check.
    (repository / "README.md").write_text("MQTT telemetry and HTTP polling.\n", encoding="utf-8")
    generation = index_generation(directory)
    (directory / generation / "metadata.json").write_text("{", encoding="utf-8")
    broken = run_list(instance)["repositories"][0]
    assert broken["index_status"] == "error"
    assert str(tmp_path) not in broken["message"]
    assert "MQTT" not in broken["message"]


def test_unsynced_managed_repository_is_unavailable_not_missing(tmp_path, fake_embeddings):
    root = tmp_path / "managed"
    root.mkdir()
    instance = MCPService(
        MCPSettings(
            root,
            tmp_path / "indexes",
            MODEL,
            "Managed repositories",
            repository_url="https://github.com/example/project.git",
        ),
        embedding_factory=lambda model, **kwargs: fake_embeddings,
    )
    item = run_list(instance)["repositories"][0]
    assert item["availability"] == "unavailable"
    assert item["index_status"] == "unavailable"
    assert "sync" in item["message"]


def test_mcp_discovers_local_checkout_and_managed_repository(tmp_path, fake_embeddings):
    local = tmp_path / "local"
    managed = tmp_path / "managed"
    local.mkdir()
    (local / ".git").mkdir()
    managed.mkdir()
    instance = MCPService(
        MCPSettings(
            repository_root=managed,
            index_root=tmp_path / "indexes",
            embedding_model=MODEL,
            repository_label="Managed repositories",
            repository_url="https://github.com/example/project.git",
            local_repository_root=local,
        ),
        embedding_factory=lambda model, **kwargs: fake_embeddings,
    )

    repositories, legacy, labels = instance._discover()

    assert [repository.label for repository in repositories] == [
        "Local - local",
        "Managed - example/project",
    ]
    assert not legacy
    assert labels[repositories[0].identity] == "Local - local"
    assert labels[repositories[1].identity] == "Managed - example/project"


def test_broken_current_symlink_is_reported_as_error_not_missing(
    repository, tmp_path, fake_embeddings
):
    _, directory = prepare_index(repository, tmp_path / "indexes", fake_embeddings)
    pointer = directory / "current"
    pointer.unlink()
    try:
        pointer.symlink_to(directory / "missing-generation")
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available in this environment.")
    item = run_list(service(repository, tmp_path / "indexes", fake_embeddings))["repositories"][0]
    assert item["index_status"] == "error"
    assert "missing" not in item["message"].casefold()


def test_search_returns_exact_indexed_excerpt_and_provenance_without_writes(
    repository, tmp_path, fake_embeddings
):
    index_root = tmp_path / "indexes"
    item, directory = prepare_index(repository, index_root, fake_embeddings)
    generation = index_generation(directory)
    instance = service(repository, index_root, fake_embeddings)
    result = run_search(instance, "MQTT", item.identity)

    assert result["scope"] == item.identity
    assert result["method"] == "semantic"
    source = result["sources"][0]
    assert source == {
        "repository_id": item.identity,
        "repository_label": "repository",
        "path": "README.md",
        "start_line": 1,
        "end_line": 1,
        "excerpt": "MQTT telemetry and HTTP polling." + os.linesep,
    }
    assert index_generation(directory) == generation
    assert all(".env" not in value["path"] for value in result["sources"])


@pytest.mark.parametrize(
    ("query", "repository_id", "method", "message"),
    [
        (" ", "all", "semantic", "non-whitespace"),
        ("x" * 2001, "all", "semantic", "2,000"),
        ("valid", "all", "Iterative", "method"),
        ("valid", "unknown", "keyword", "Unknown repository_id"),
    ],
)
def test_search_rejects_invalid_inputs(
    repository, tmp_path, fake_embeddings, query, repository_id, method, message
):
    instance = service(repository, tmp_path / "indexes", fake_embeddings)
    with pytest.raises(ToolError, match=message):
        run_search(instance, query, repository_id, method)


def test_all_scope_fails_instead_of_searching_a_subset(tmp_path, fake_embeddings):
    root = tmp_path / "repos"
    root.mkdir()
    first = root / "alpha"
    first.mkdir()
    subprocess.run(["git", "init", "-q", str(first)], check=True)
    (first / "README.md").write_text("shared content\n", encoding="utf-8")
    second = root / "beta"
    subprocess.run(["git", "clone", "-q", str(first), str(second)], check=True)
    repositories = discover_repositories(root)
    index_root = tmp_path / "indexes"
    first_directory = index_directory(index_root, repositories[0])
    build_index(
        scan_repository(repositories[0].path),
        repositories[0].path,
        first_directory,
        MODEL,
        fake_embeddings,
    )
    instance = MCPService(
        MCPSettings(root, index_root, MODEL, "configured"),
        embedding_factory=lambda model, **kwargs: fake_embeddings,
    )
    with pytest.raises(ToolError, match="index is missing"):
        run_search(instance, "shared", "all")


def test_search_requires_local_embeddings_and_does_not_download(
    repository, tmp_path, fake_embeddings
):
    item, _ = prepare_index(repository, tmp_path / "indexes", fake_embeddings)
    calls = []

    def factory(model, **kwargs):
        calls.append((model, kwargs))
        return fake_embeddings

    instance = MCPService(settings(repository, tmp_path / "indexes"), embedding_factory=factory)
    run_search(instance, "MQTT", item.identity)
    assert calls == [(MODEL, {"local_files_only": True})]


def test_all_search_is_globally_ranked_and_disambiguates_duplicate_labels(
    tmp_path, fake_embeddings, monkeypatch
):
    from rag_repo.mcp import server as mcp_server

    first = tmp_path / "first"
    second = tmp_path / "second"
    for directory in (first, second):
        directory.mkdir()
        subprocess.run(["git", "init", "-q", str(directory)], check=True)
        (directory / "README.md").write_text("common repository evidence\n", encoding="utf-8")
    repositories = (
        Repository("a" * 64, "same-label", first),
        Repository("b" * 64, "same-label", second),
    )
    root = tmp_path / "indexes"
    for repository in repositories:
        build_index(
            scan_repository(repository.path),
            repository.path,
            index_directory(root, repository),
            MODEL,
            fake_embeddings,
        )
    monkeypatch.setattr(
        mcp_server,
        "repository_scope",
        lambda *args, **kwargs: (
            repositories,
            False,
            {
                repositories[0].identity: "same-label (a)",
                repositories[1].identity: "same-label (b)",
            },
        ),
    )
    instance = MCPService(
        MCPSettings(tmp_path, root, MODEL, "configured"),
        embedding_factory=lambda model, **kwargs: fake_embeddings,
    )
    listed = run_list(instance)["repositories"]
    assert [item["label"] for item in listed] == ["same-label (a)", "same-label (b)"]
    result = run_search(instance, "common", "all", "keyword")
    assert result["scope"] == "all"
    assert [source["repository_id"] for source in result["sources"]] == [
        "a" * 64,
        "b" * 64,
    ]


def test_response_limit_fails_instead_of_truncating(
    repository, tmp_path, fake_embeddings, monkeypatch
):
    from rag_repo.mcp import server as mcp_server

    item, _ = prepare_index(repository, tmp_path / "indexes", fake_embeddings)
    monkeypatch.setattr(mcp_server, "MAX_MCP_RESPONSE_BYTES", 1)
    instance = service(repository, tmp_path / "indexes", fake_embeddings)
    with pytest.raises(ToolError, match="64 KB response limit"):
        run_search(instance, "MQTT", item.identity)


def test_search_returns_at_most_six_complete_sources(
    repository, tmp_path, fake_embeddings, monkeypatch
):
    from rag_repo.mcp import server as mcp_server

    item, _ = prepare_index(repository, tmp_path / "indexes", fake_embeddings)
    excerpts = [f"line {number}\n" for number in range(8)]

    def many_sources(indexes, embeddings, question, method, **kwargs):
        return [
            Source(item.label, Chunk(f"src/{number}.py", number + 1, number + 1, text))
            for number, text in enumerate(excerpts)
        ]

    monkeypatch.setattr(mcp_server, "retrieve_sources", many_sources)
    result = run_search(
        service(repository, tmp_path / "indexes", fake_embeddings), "question", item.identity
    )
    assert len(result["sources"]) == 6
    assert [source["excerpt"] for source in result["sources"]] == excerpts[:6]
    assert result["sources"][-1]["start_line"] == 6


def test_search_reports_cooperative_timeout_without_partial_results(
    repository, tmp_path, fake_embeddings, monkeypatch
):
    from rag_repo.mcp import server as mcp_server

    item, _ = prepare_index(repository, tmp_path / "indexes", fake_embeddings)
    monkeypatch.setattr(mcp_server, "MCP_OPERATION_TIMEOUT_SECONDS", 0)
    with pytest.raises(ToolError, match="120-second cooperative time limit"):
        run_search(
            service(repository, tmp_path / "indexes", fake_embeddings), "MQTT", item.identity
        )


def test_search_cancellation_keeps_concurrency_slot_until_worker_exits(
    repository, tmp_path, fake_embeddings, monkeypatch
):
    from rag_repo.mcp import server as mcp_server

    item, _ = prepare_index(repository, tmp_path / "indexes", fake_embeddings)
    entered = threading.Event()
    release = threading.Event()

    def blocked_retrieve(*args, check, **kwargs):
        entered.set()
        release.wait(5)
        check()
        return []

    monkeypatch.setattr(mcp_server, "retrieve_sources", blocked_retrieve)
    instance = service(repository, tmp_path / "indexes", fake_embeddings)

    async def cancel_search():
        task = asyncio.create_task(instance.search_repositories("MQTT", item.identity))
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(ToolError, match="busy"):
            instance._enter_operation()
        release.set()
        acquired = await asyncio.wait_for(
            asyncio.to_thread(instance._operation_slot.acquire, True, 5), timeout=5
        )
        assert acquired
        instance._leave_operation()

    asyncio.run(cancel_search())


def test_mcp_protocol_exposes_read_only_structured_tools(repository, tmp_path, fake_embeddings):
    server = create_server(
        settings(repository, tmp_path / "indexes"),
        embedding_factory=lambda model, **kwargs: fake_embeddings,
    )

    async def protocol_check():
        async with create_connected_server_and_client_session(server) as client:
            await client.initialize()
            tools = await client.list_tools()
            by_name = {tool.name: tool for tool in tools.tools}
            assert set(by_name) == {"list_repositories", "search_repositories"}
            assert all(tool.annotations.readOnlyHint for tool in by_name.values())
            listed = await client.call_tool("list_repositories", {})
            assert listed.structuredContent["repositories"][0]["index_status"] == "missing"

    asyncio.run(protocol_check())


def test_indexed_sources_do_not_expand_repository_scope_or_follow_symlink(
    repository, tmp_path, fake_embeddings
):
    hidden = repository / "linked.md"
    target = tmp_path / "external-secret.md"
    target.write_text("external credential content\n", encoding="utf-8")
    try:
        hidden.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("Symlink creation is not available in this environment.")
    item, _ = prepare_index(repository, tmp_path / "indexes", fake_embeddings)
    result = run_search(
        service(repository, tmp_path / "indexes", fake_embeddings),
        "external credential",
        item.identity,
        "keyword",
    )
    assert result["sources"] == []
    assert all("external-secret" not in source["path"] for source in result["sources"])
