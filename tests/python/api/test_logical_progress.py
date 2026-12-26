import json

import pytest
from rag_repo.api.answer_worker import AnswerResult, AnswerWorker
from rag_repo.api.lifecycle import JobManager
from rag_repo.core.answer_contract import LogicalAnswerProgress, normalize_activity


def _activity(sequence, content):
    return {
        "sequence": sequence,
        "action": "Show code",
        "status": "ready to display",
        "request": {"language": "text"},
        "result": {"content": content},
    }


def test_logical_progress_snapshots_are_immutable_and_keep_event_sequences():
    result = AnswerResult(
        details={"activity": [_activity(1, "first")]},
        logical_progress_enabled=True,
    )
    worker = AnswerWorker(lambda _worker: None)

    worker.publish(result)
    first = worker.snapshot().logical_progress
    result.details["activity"].append(_activity(2, "second"))
    worker.publish(result)
    second = worker.snapshot().logical_progress

    assert first.completeness == "complete"
    assert [event.sequence for event in first.activity] == [1]
    assert [event.sequence for event in second.activity] == [1, 2]
    with pytest.raises(TypeError):
        first.activity[0].result["content"] = "changed"
    assert second.activity[0].result["content"] == "first"


def test_logical_progress_reduction_is_signaled_and_does_not_renumber_events():
    progress = LogicalAnswerProgress(
        completeness="complete",
        activity=normalize_activity([_activity(4, "x" * 10_000), _activity(7, "y" * 10_000)]),
    )

    reduced = progress.bounded(max_bytes=2_000)
    wire = reduced.to_dict()

    assert reduced.completeness == "reduced"
    assert [event["sequence"] for event in wire["activity"]] == [4, 7]
    assert all(not event["request"] and not event["result"] for event in wire["activity"])
    unavailable = progress.bounded(max_bytes=100)
    assert unavailable.completeness == "unavailable"
    assert unavailable.activity == ()
    assert len(json.dumps(unavailable.to_dict()).encode("utf-8")) <= 100
    with pytest.raises(ValueError, match="completeness marker"):
        progress.bounded(max_bytes=1)


def test_normalized_activity_rejects_unstable_sequences():
    with pytest.raises(ValueError, match="sequence"):
        normalize_activity([_activity(2, "first"), _activity(2, "duplicate")])


def test_agent_answer_exposes_complete_logical_progress(monkeypatch):
    from types import SimpleNamespace

    from rag_repo.api import answer_worker
    from rag_repo.core.answer_contract import AnswerContext, AnswerScope, RepositorySnapshot

    decisions = iter(
        [
            '{"action":"search","query":"configuration"}',
            '{"action":"finish","insufficient_evidence":true}',
        ]
    )
    monkeypatch.setattr(AnswerWorker, "generate", lambda *_args, **_kwargs: next(decisions))
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [])
    repository = SimpleNamespace(path="repo", label="Example", identity="repo-1")
    context = AnswerContext(
        question="Where is configuration?",
        mode="Agent",
        model="model",
        scope=AnswerScope(kind="repository", repository_id="repo-1"),
        snapshots=(RepositorySnapshot("repo-1", "Example", "gen-1"),),
    )
    worker = AnswerWorker(lambda _worker: None)

    result = answer_worker.answer(
        worker,
        question=context.question,
        method="Agent",
        model="model",
        base_url="http://ollama",
        loaded=[(repository, object(), [], {})],
        all_repositories=False,
        get_embeddings=object,
        context=context,
    )
    progress = worker.snapshot().logical_progress

    assert result.logical_result.outcome == "insufficient_evidence"
    assert progress.completeness == "complete"
    assert [event.sequence for event in progress.activity] == [1, 2]
    assert [event.action for event in progress.activity] == ["search", "finish"]


def test_job_progress_storage_is_detached_from_mutable_callers():
    jobs = JobManager()
    job_id, _ = jobs.admit(
        operation="answer",
        session_id="session",
        client_token="token",
        idempotency_key="progress",
        request={},
    )
    progress = {
        "completeness": "complete",
        "logical_progress": {
            "completeness": "complete",
            "activity": [{"sequence": 1, "action": "search"}],
        },
    }

    jobs.set_progress(job_id, progress)
    progress["logical_progress"]["activity"][0]["sequence"] = 99
    snapshot = jobs.get(job_id)
    snapshot.progress["logical_progress"]["activity"][0]["sequence"] = 88

    assert jobs.get(job_id).progress["logical_progress"]["activity"][0]["sequence"] == 1


def test_api_marks_oversized_progress_as_reduced():
    from fastapi.testclient import TestClient
    from rag_repo.api.server import create_app
    from test_api_contract import _authorized_headers

    client = TestClient(create_app(None, client_tokens={"test-token"}))
    with client:
        headers = _authorized_headers(client)
        job_id, _ = client.app.state.jobs.admit(
            operation="answer",
            session_id=headers["X-Session-ID"],
            client_token="test-token",
            idempotency_key="oversized-progress",
            request={},
        )
        event = {
            "sequence": 1,
            "action": "show_code",
            "status": "ready_to_display",
            "request": {"language": "text"},
            "result": {"content": "x" * (1024 * 1024)},
        }
        client.app.state.jobs.set_progress(
            job_id,
            {
                "phase": "Model response",
                "details": {"activity": [event]},
                "completeness": "complete",
                "logical_progress": {
                    "completeness": "complete",
                    "activity": [event],
                },
            },
        )

        response = client.get(f"/v1/jobs/{job_id}", headers=headers)

    assert response.status_code == 200
    progress = response.json()["progress"]
    assert progress["completeness"] == "reduced"
    assert progress["logical_progress"]["completeness"] == "reduced"
    assert progress["logical_progress"]["activity"] == [
        {
            "sequence": 1,
            "action": "show_code",
            "status": "ready_to_display",
            "request": {},
            "result": {},
        }
    ]
    assert progress["publication"] == "pending"


def test_api_marks_unserializable_progress_unavailable():
    from fastapi.testclient import TestClient
    from rag_repo.api.server import create_app
    from test_api_contract import _authorized_headers

    client = TestClient(create_app(None, client_tokens={"test-token"}))
    with client:
        headers = _authorized_headers(client)
        job_id, _ = client.app.state.jobs.admit(
            operation="answer",
            session_id=headers["X-Session-ID"],
            client_token="test-token",
            idempotency_key="unavailable-progress",
            request={},
        )
        event = {
            "sequence": 1,
            "action": "show_code",
            "status": "ready_to_display",
            "request": {"language": "text"},
            "result": {"content": "x" * 10_000},
        }
        client.app.state.jobs.set_progress(
            job_id,
            {
                "phase": "Finishing",
                "details": {"activity": [event]},
                "completeness": "complete",
                "logical_progress": {
                    "completeness": "complete",
                    "activity": [event],
                },
            },
        )
        client.app.state.jobs.complete(
            job_id,
            state="success",
            result={"answer": "x" * 1_048_500},
        )

        response = client.get(f"/v1/jobs/{job_id}", headers=headers)

    assert response.status_code == 200
    assert response.json()["state"] == "failure"
    assert response.json()["progress"]["completeness"] == "unavailable"
    assert response.json()["progress"]["logical_progress"] == {
        "completeness": "unavailable",
        "activity": [],
    }
    assert response.json()["progress"]["publication"] == "not_published"


def _general_service(monkeypatch, *, verify_pinned_answer=None):
    from pathlib import Path

    from rag_repo.api.services import RAGServices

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
    if verify_pinned_answer is not None:
        monkeypatch.setattr(service, "verify_pinned_answer", verify_pinned_answer)
    return service


def _wait_for_terminal_job(client, headers, job_id):
    import time

    for _ in range(200):
        job = client.get(f"/v1/jobs/{job_id}", headers=headers).json()
        if job["state"] not in {"queued", "running", "cancelling"}:
            return job
        time.sleep(0.01)
    pytest.fail("Answer job did not reach a terminal state.")


def test_loading_model_progress_reports_phase_time_separately(monkeypatch):
    from threading import Event

    from fastapi.testclient import TestClient
    from rag_repo.api.server import create_app
    from test_api_contract import _authorized_headers

    service = _general_service(monkeypatch)
    started, release = Event(), Event()

    def respond(**_kwargs):
        started.set()
        assert release.wait(5)
        from rag_repo.core.agent_harness import AgentResult

        return AgentResult("Answer.", [], [], "answered")

    monkeypatch.setattr("rag_repo.api.answer_worker.run_agent_harness", respond)
    monkeypatch.setattr("rag_repo.api.server.perf_counter", lambda: 20.0)
    with TestClient(create_app(service, client_tokens={"test-token"})) as client:
        headers = _authorized_headers(client)
        response = client.post(
            "/v1/answer-jobs",
            headers={**headers, "Idempotency-Key": "loading-phase-time"},
            json={
                "question": "Question",
                "repository_scope": "none",
                "model": "model",
                "method": "Agent",
            },
        )
        try:
            assert started.wait(2)
            monkeypatch.setattr(
                AnswerWorker,
                "snapshot",
                lambda _self: AnswerResult(phase="Loading model", started=10.0, phase_started=18.0),
            )
            progress = client.get(f"/v1/jobs/{response.json()['id']}", headers=headers).json()[
                "progress"
            ]
            assert progress["elapsed"] == 10.0
            assert progress["phase_elapsed"] == 2.0
        finally:
            release.set()


def test_api_withholds_logical_result_until_final_publication_checks(monkeypatch):
    from threading import Event

    from fastapi.testclient import TestClient
    from rag_repo.api.server import create_app
    from test_api_contract import _authorized_headers

    checks_started = Event()
    allow_publication = Event()
    generation_started = Event()
    allow_generation = Event()

    def verify(_prepared):
        checks_started.set()
        assert allow_publication.wait(5)

    service = _general_service(monkeypatch, verify_pinned_answer=verify)

    def generate(*_args, **_kwargs):
        generation_started.set()
        assert allow_generation.wait(5)
        return '{"action":"finish","answer":"Hello."}'

    monkeypatch.setattr(
        AnswerWorker,
        "generate",
        generate,
    )
    client = TestClient(create_app(service, client_tokens={"test-token"}))
    with client:
        headers = _authorized_headers(client)
        response = client.post(
            "/v1/answer-jobs",
            headers={**headers, "Idempotency-Key": "logical-publication"},
            json={
                "question": "Hello?",
                "repository_scope": "none",
                "model": "model",
                "method": "Agent",
            },
        )
        job_id = response.json()["id"]
        try:
            assert generation_started.wait(2)
            allow_generation.set()
            assert checks_started.wait(5)
            pending = client.get(f"/v1/jobs/{job_id}", headers=headers).json()
            assert pending["state"] == "running"
            assert pending["progress"]["publication"] == "pending"
            assert pending["progress"]["completeness"] == "complete"
            assert [
                event["action"] for event in pending["progress"]["logical_progress"]["activity"]
            ] == ["finish"]
            assert "outcome" not in pending["progress"]["logical_progress"]
            assert "logical_result" not in pending["progress"]
            assert "result" not in pending
        finally:
            allow_publication.set()

        completed = _wait_for_terminal_job(client, headers, job_id)
    assert completed["state"] == "success"
    assert completed["progress"]["publication"] == "published"
    assert completed["result"]["logical_result"]["outcome"] == "answered"
    assert completed["result"]["logical_result"]["context"]["scope"] == {"kind": "none"}


@pytest.mark.parametrize(
    ("decision", "terminal_state", "expected_action"),
    [
        ('{"action":"invalid"}', "failure", "show_code"),
        ('{"action":"unused"}', "cancelled", "show_code"),
    ],
)
def test_api_retains_partial_logical_progress_on_failure_and_cancellation(
    monkeypatch, decision, terminal_state, expected_action
):
    from fastapi.testclient import TestClient
    from rag_repo.api.server import create_app
    from test_api_contract import _authorized_headers

    service = _general_service(monkeypatch)
    if terminal_state == "failure":
        decisions = iter(
            [
                '{"action":"show_code","language":"text","content":"partial"}',
                decision,
            ]
        )
        monkeypatch.setattr(AnswerWorker, "generate", lambda *_args, **_kwargs: next(decisions))
    else:
        monkeypatch.setattr(
            AnswerWorker,
            "generate",
            lambda *_args, **_kwargs: (
                '{"action":"show_code","language":"text","content":"partial"}'
            ),
        )
        publish = AnswerWorker.publish

        def publish_then_cancel(worker, result):
            publish(worker, result)
            if result.details.get("activity"):
                worker.cancel()

        monkeypatch.setattr(AnswerWorker, "publish", publish_then_cancel)

    client = TestClient(create_app(service, client_tokens={"test-token"}))
    with client:
        headers = _authorized_headers(client)
        response = client.post(
            "/v1/answer-jobs",
            headers={
                **headers,
                "Idempotency-Key": f"logical-{terminal_state}",
            },
            json={
                "question": "Show code",
                "repository_scope": "none",
                "model": "model",
                "method": "Agent",
            },
        )
        job = _wait_for_terminal_job(client, headers, response.json()["id"])

    assert job["state"] == terminal_state
    assert job["progress"]["publication"] == "not_published"
    assert job["progress"]["completeness"] == "complete"
    assert [event["action"] for event in job["progress"]["logical_progress"]["activity"]] == [
        expected_action
    ]
