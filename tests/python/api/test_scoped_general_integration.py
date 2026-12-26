import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from rag_repo.api import answer_worker
from rag_repo.api.answer_worker import AnswerWorker
from rag_repo.api.services import RAGServices
from rag_repo.core.answer_contract import AnswerContext, AnswerScope, RepositorySnapshot
from rag_repo.core.chunking import Chunk


def test_scoped_general_uses_grounded_harness_and_preserves_wire_activity(monkeypatch):
    chunk = Chunk(path="guide.md", start_line=1, end_line=1, text="Use the local service.")
    repository = SimpleNamespace(path="repo", label="Example", identity="repo-1")
    decisions = iter(
        [
            '{"action":"search","query":"service"}',
            '{"action":"show_code","language":"text","content":"example","evidence_ids":["S1"]}',
            '{"action":"finish","evidence":["S1"]}',
        ]
    )
    modes = []
    progress = []

    def generate(_worker, _prompt, _model, _base_url, _timeout, **mode):
        modes.append(mode)
        progress.append(_worker.snapshot().logical_activity)
        return next(decisions) if mode.get("agent_decision") else "Use the local service. [1]"

    monkeypatch.setattr(AnswerWorker, "generate", generate)
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [chunk])
    result = answer_worker.answer(
        AnswerWorker(lambda _: None),
        question="How?",
        method="Agent",
        model="model",
        base_url="http://ollama",
        loaded=[(repository, object(), [chunk], {})],
        all_repositories=False,
        get_embeddings=object,
        context=AnswerContext(
            question="How?",
            mode="Agent",
            model="model",
            scope=AnswerScope(kind="repository", repository_id="repo-1"),
            snapshots=(RepositorySnapshot("repo-1", "Example", "gen-1"),),
        ),
    )
    assert result.answer == "Use the local service. [1]"
    assert result.sources[0].chunk == chunk
    assert [event["action"] for event in result.details["activity"]] == [
        "Search",
        "Show code",
        "Finish",
    ]
    assert modes[0]["agent_decision"] is True
    assert not modes[0].get("repository_free_decision", False)
    assert result.logical_result.outcome == "answered"
    assert result.logical_result.sources[0].evidence_id == "S1"
    assert result.logical_result.sources[0].repository_id == "repo-1"
    assert result.logical_result.activity[1].action == "show_code"
    assert progress[1][0].action == "search"


def test_scoped_general_admission_and_freshness(monkeypatch):
    repository = SimpleNamespace(identity="repo-1", label="Example", available=True, path=Path("."))
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("indexes"),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model", lambda _model: None)
    monkeypatch.setattr(service, "model_allocation", lambda _model: ("CPU", None))
    monkeypatch.setattr(service, "configured_model_names", lambda: ["model"])
    monkeypatch.setattr(service, "discover", lambda: ([repository], False, {"repo-1": "Example"}))
    monkeypatch.setattr(Path, "is_file", lambda _path: True)
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory", lambda *_args, **_kwargs: Path(".")
    )
    monkeypatch.setattr("rag_repo.api.services.index_generation", lambda _directory: "gen-1")
    monkeypatch.setattr("rag_repo.api.services.index_is_current", lambda *_args: True)
    monkeypatch.setattr(
        "rag_repo.api.services.load_repository_snapshot",
        lambda *_args, **_kwargs: SimpleNamespace(
            repository=repository, index=object(), chunks=[], metadata={}, size_bytes=1
        ),
    )
    prepared = service.prepare_answer(
        question="Question?", repository_scope="repo-1", model="model", method="Agent"
    )
    assert prepared.context.snapshots[0].generation == "gen-1"
    monkeypatch.setattr("rag_repo.api.services.index_generation", lambda _directory: "gen-2")
    with pytest.raises(ValueError, match="index changed"):
        service.verify_pinned_answer(prepared)
    with pytest.raises(ValueError):
        service.prepare_answer(
            question="Question?", repository_scope="all", model="model", method="Agent"
        )


def test_repository_free_general_keeps_existing_wire_behavior(monkeypatch):
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("indexes"),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model", lambda _model: None)
    monkeypatch.setattr(service, "model_allocation", lambda _model: ("CPU", None))
    monkeypatch.setattr(service, "configured_model_names", lambda: ["model"])
    monkeypatch.setattr(service, "discover", lambda: pytest.fail("No index should be needed."))
    monkeypatch.setattr(
        AnswerWorker, "generate", lambda *_args, **_kwargs: '{"action":"finish","answer":"Hello."}'
    )
    prepared = service.prepare_answer(
        question="Hello?", repository_scope="none", model="model", method="Agent"
    )
    result = prepared.worker.work(prepared.worker)
    wire = service.serialize_answer(prepared, result)
    assert wire["answer"] == "Hello."
    assert wire["sources"] == []
    assert wire["attribution"]["repository_scope"] == "Agent (no repository)"
    assert result.logical_result.context.scope.kind == "none"
    assert result.logical_result.outcome == "answered"


def test_scoped_general_http_job_remains_session_owned(monkeypatch):
    from fastapi.testclient import TestClient
    from rag_repo.api.server import create_app
    from test_api_contract import _authorized_headers

    chunk = Chunk(path="guide.md", start_line=1, end_line=1, text="Evidence.")
    repository = SimpleNamespace(identity="repo-1", label="Example", available=True, path=Path("."))
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("indexes"),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model", lambda _model: None)
    monkeypatch.setattr(service, "model_allocation", lambda _model: ("CPU", None))
    monkeypatch.setattr(service, "configured_model_names", lambda: ["model"])
    monkeypatch.setattr(service, "discover", lambda: ([repository], False, {"repo-1": "Example"}))
    monkeypatch.setattr(service, "embeddings", object)
    monkeypatch.setattr(service, "verify_pinned_answer", lambda _prepared: None)
    monkeypatch.setattr(service, "verify_pinned_generations", lambda _prepared: None)
    monkeypatch.setattr(Path, "is_file", lambda _path: True)
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory", lambda *_args, **_kwargs: Path(".")
    )
    monkeypatch.setattr("rag_repo.api.services.index_generation", lambda _directory: "gen-1")
    monkeypatch.setattr("rag_repo.api.services.index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(
        "rag_repo.api.services.load_repository_snapshot",
        lambda *_args, **_kwargs: SimpleNamespace(
            repository=repository, index=object(), chunks=[chunk], metadata={}, size_bytes=1
        ),
    )
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [chunk])
    decisions = iter(
        [
            '{"action":"search","query":"evidence"}',
            '{"action":"finish","evidence":["S1"]}',
        ]
    )
    monkeypatch.setattr(
        AnswerWorker,
        "generate",
        lambda _worker, _prompt, _model, _base_url, _timeout, **mode: (
            next(decisions) if mode.get("agent_decision") else "Evidence. [1]"
        ),
    )
    client = TestClient(create_app(service, client_tokens={"test-token"}))
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "scoped-general"},
        json={
            "question": "How?",
            "repository_scope": "repo-1",
            "model": "model",
            "method": "Agent",
        },
    )
    assert response.status_code == 202
    job_id = response.json()["id"]
    for _ in range(100):
        job = client.get(f"/v1/jobs/{job_id}", headers=headers).json()
        if job["state"] not in {"queued", "running"}:
            break
        time.sleep(0.01)
    assert job["state"] == "success"
    assert job["result"]["answer"] == "Evidence. [1]"
    assert job["result"]["sources"][0]["repository_id"] == "repo-1"
    other_headers = _authorized_headers(client)
    assert client.get(f"/v1/jobs/{job_id}", headers=other_headers).status_code == 404


def test_scoped_general_failure_retains_partial_logical_activity(monkeypatch):
    from rag_repo.core.agent_harness import AgentHarnessError

    chunk = Chunk(path="guide.md", start_line=1, end_line=1, text="Evidence.")
    repository = SimpleNamespace(path="repo", label="Example", identity="repo-1")
    decisions = iter(
        [
            '{"action":"search","query":"evidence"}',
            '{"action":"show_code","language":"text","content":"example","evidence_ids":["S1"]}',
            '{"action":"invalid"}',
        ]
    )
    monkeypatch.setattr(AnswerWorker, "generate", lambda *_args, **_kwargs: next(decisions))
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [chunk])
    worker = AnswerWorker(lambda _: None)
    context = AnswerContext(
        question="How?",
        mode="Agent",
        model="model",
        scope=AnswerScope(kind="repository", repository_id="repo-1"),
        snapshots=(RepositorySnapshot("repo-1", "Example", "gen-1"),),
    )
    with pytest.raises(AgentHarnessError):
        answer_worker.answer(
            worker,
            question="How?",
            method="Agent",
            model="model",
            base_url="http://ollama",
            loaded=[(repository, object(), [chunk], {})],
            all_repositories=False,
            get_embeddings=object,
            context=context,
        )
    logical = worker.snapshot().logical_result
    assert logical.outcome == "failed"
    assert logical.answer is None
    assert logical.sources == ()
    assert logical.partial
    assert [event.action for event in logical.activity] == ["search", "show_code"]


@pytest.mark.parametrize("finish_only", [False, True])
def test_scoped_general_transport_selects_finish_schema(finish_only):
    from rag_repo.api.ollama_transport import GenerationCancellation, generate
    from rag_repo.core.agent_harness import (
        AGENT_DECISION_SCHEMA,
        AGENT_FINISH_DECISION_SCHEMA,
    )
    from test_ollama_transport import FakeStream, FakeTransport, frame

    transport = FakeTransport(FakeStream([frame("{}", True)]))
    generate(
        "p",
        "m",
        "http://ollama",
        GenerationCancellation(),
        agent_decision=True,
        agent_finish_only=finish_only,
        transport=transport,
    )
    schema = AGENT_FINISH_DECISION_SCHEMA if finish_only else AGENT_DECISION_SCHEMA
    assert json.loads(transport.request.content)["format"] == schema
