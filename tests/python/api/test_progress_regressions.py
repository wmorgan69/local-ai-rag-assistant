import json
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient
from rag_repo.api.answer_worker import AnswerResult, AnswerWorker
from rag_repo.api.lifecycle import JobManager
from rag_repo.api.server import create_app
from rag_repo.core.answer_contract import LogicalAnswerProgress
from test_api_contract import _authorized_headers
from test_logical_progress import _general_service, _wait_for_terminal_job


@pytest.mark.parametrize(
    "decision",
    [
        '{"action":"show_code","language":"text","content":"\\ud800"}',
        '{"action":"show_mermaid","content":"\\udfff"}',
        '{"action":"finish","answer":"\\ud800"}',
    ],
)
def test_invalid_model_unicode_fails_job_without_publishing(monkeypatch, decision):
    service = _general_service(monkeypatch)
    monkeypatch.setattr(AnswerWorker, "generate", lambda *_args, **_kwargs: decision)
    client = TestClient(create_app(service, client_tokens={"test-token"}))
    with client:
        headers = _authorized_headers(client)
        response = client.post(
            "/v1/answer-jobs",
            headers={**headers, "Idempotency-Key": "invalid-unicode"},
            json={
                "question": "Show code",
                "repository_scope": "none",
                "model": "model",
                "method": "Agent",
            },
        )
        job = _wait_for_terminal_job(client, headers, response.json()["id"])

    assert job["state"] == "failure"
    assert job["error"]["code"] == "answer_failed"
    assert job["progress"]["publication"] == "not_published"
    assert job["progress"]["logical_progress"]["activity"] == []
    assert "result" not in job


@pytest.mark.parametrize("failure_site", ["logical", "details"])
def test_progress_serialization_failure_terminates_job_safely(monkeypatch, failure_site):
    service = _general_service(monkeypatch)
    generation_started, release_generation = Event(), Event()

    def generate(*_args, **_kwargs):
        generation_started.set()
        assert release_generation.wait(5)
        return '{"action":"finish","answer":"Hi"}'

    def broken_bounded(_self, *, max_bytes):
        raise UnicodeEncodeError("utf-8", "\ud800", 0, 1, "invalid")

    monkeypatch.setattr(AnswerWorker, "generate", generate)
    if failure_site == "logical":
        monkeypatch.setattr(LogicalAnswerProgress, "bounded", broken_bounded)
    else:
        original_snapshot = AnswerWorker.snapshot

        def malformed_snapshot(worker):
            snapshot = original_snapshot(worker)
            if snapshot is not None:
                snapshot.details["stage"] = "\ud800"
            return snapshot

        monkeypatch.setattr(AnswerWorker, "snapshot", malformed_snapshot)
    client = TestClient(create_app(service, client_tokens={"test-token"}))
    with client:
        headers = _authorized_headers(client)
        response = client.post(
            "/v1/answer-jobs",
            headers={**headers, "Idempotency-Key": "broken-progress"},
            json={
                "question": "Hello",
                "repository_scope": "none",
                "model": "model",
                "method": "Agent",
            },
        )
        try:
            assert generation_started.wait(5)
            job = _wait_for_terminal_job(client, headers, response.json()["id"])
            assert "termination is unconfirmed" in job["error"]["message"].lower()
        finally:
            release_generation.set()

    assert job["state"] == "failure"
    assert job["error"]["code"] == "answer_failed"
    assert job["progress"]["logical_progress"] == {"completeness": "unavailable", "activity": []}
    assert job["progress"]["publication"] == "not_published"
    assert "result" not in job


def test_older_snapshot_cannot_replace_newer_or_terminal_progress():
    worker = AnswerWorker(lambda _worker: None)
    result = AnswerResult(details={"activity": []}, logical_progress_enabled=True)
    worker.publish(result)
    older = worker.snapshot()
    result.details["activity"].append(
        {"sequence": 1, "action": "Finish", "status": "complete", "request": {}, "result": {}}
    )
    worker.publish(result)
    newer = worker.snapshot()
    jobs = JobManager()
    job_id, _ = jobs.admit(
        operation="answer", session_id="s", client_token="t", idempotency_key="k", request={}
    )
    jobs.set_progress(job_id, {"activity": [1]}, revision=newer.revision)
    jobs.set_progress(job_id, {"activity": []}, revision=older.revision)
    assert jobs.get(job_id).progress == {"activity": [1]}
    jobs.complete(job_id, state="success", result={"answer": "done"})
    jobs.set_progress(job_id, {"activity": []}, revision=newer.revision + 1)
    assert jobs.get(job_id).progress == {"activity": [1]}


def test_interleaved_polls_cannot_replace_terminal_progress(monkeypatch):
    service = _general_service(monkeypatch)
    second_started, allow_second = Event(), Event()
    third_started, allow_finish = Event(), Event()
    old_started, release_old = Event(), Event()
    decisions = iter(
        [
            '{"action":"show_code","language":"text","content":"first"}',
            '{"action":"show_code","language":"text","content":"second"}',
            '{"action":"finish","answer":"Done"}',
        ]
    )
    calls = []

    def generate(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 2:
            second_started.set()
            assert allow_second.wait(5)
        elif len(calls) == 3:
            third_started.set()
            assert allow_finish.wait(5)
        return next(decisions)

    original_bounded = LogicalAnswerProgress.bounded

    def bounded(progress, *, max_bytes):
        if len(progress.activity) == 1 and not old_started.is_set():
            old_started.set()
            assert release_old.wait(5)
        return original_bounded(progress, max_bytes=max_bytes)

    monkeypatch.setattr(AnswerWorker, "generate", generate)
    monkeypatch.setattr(LogicalAnswerProgress, "bounded", bounded)
    client = TestClient(create_app(service, client_tokens={"test-token"}))
    with client:
        headers = _authorized_headers(client)
        response = client.post(
            "/v1/answer-jobs",
            headers={**headers, "Idempotency-Key": "interleaved-polls"},
            json={
                "question": "Show code",
                "repository_scope": "none",
                "model": "model",
                "method": "Agent",
            },
        )
        job_id = response.json()["id"]
        old_responses = []
        old_poll = Thread(
            target=lambda: old_responses.append(client.get(f"/v1/jobs/{job_id}", headers=headers))
        )
        try:
            assert second_started.wait(5)
            old_poll.start()
            assert old_started.wait(5)
            allow_second.set()
            assert third_started.wait(5)
            newer = client.get(f"/v1/jobs/{job_id}", headers=headers).json()
            assert len(newer["progress"]["logical_progress"]["activity"]) == 2
            allow_finish.set()
            terminal = _wait_for_terminal_job(client, headers, job_id)
        finally:
            allow_second.set()
            allow_finish.set()
            release_old.set()
            if old_poll.ident is not None:
                old_poll.join(5)

        assert not old_poll.is_alive()
        after_old = client.get(f"/v1/jobs/{job_id}", headers=headers).json()

    assert terminal["state"] == "success"
    for job in (old_responses[0].json(), after_old):
        assert job["state"] == "success"
        assert job["progress"]["publication"] == "published"
        assert [event["action"] for event in job["progress"]["logical_progress"]["activity"]] == [
            "show_code",
            "show_code",
            "finish",
        ]


def test_near_limit_result_survives_unavailable_progress():
    client = TestClient(create_app(None, client_tokens={"test-token"}))
    with client:
        headers = _authorized_headers(client)
        job_id, _ = client.app.state.jobs.admit(
            operation="answer",
            session_id=headers["X-Session-ID"],
            client_token="test-token",
            idempotency_key="near-limit",
            request={},
        )
        event = {
            "sequence": 1,
            "action": "show_code",
            "status": "ready_to_display",
            "request": {},
            "result": {"content": "x" * 10_000},
        }
        client.app.state.jobs.set_progress(
            job_id,
            {
                "phase": "Finishing",
                "logical_progress": {
                    "completeness": "complete",
                    "activity": [{**event, "sequence": n} for n in range(1, 101)],
                },
                "completeness": "complete",
                "publication": "pending",
            },
        )
        result = {"answer": "y" * 1_045_000}
        client.app.state.jobs.complete(job_id, state="success", result=result)
        response = client.get(f"/v1/jobs/{job_id}", headers=headers)

    job = response.json()
    assert response.status_code == 200
    assert len(json.dumps(job, ensure_ascii=False).encode("utf-8")) <= 1024 * 1024
    assert job["state"] == "success"
    assert job["result"] == result
    assert job["progress"]["completeness"] == "unavailable"
    assert job["progress"]["publication"] == "published"
