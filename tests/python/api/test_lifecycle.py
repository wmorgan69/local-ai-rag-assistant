import time

import pytest
from rag_repo.api.lifecycle import (
    RESULT_RETENTION_SECONDS,
    JobManager,
    LifecycleError,
    SessionManager,
)


def test_idempotency_reuse_and_conflict():
    jobs = JobManager()
    first, repeated = jobs.admit(
        operation="answer",
        session_id="session-one",
        client_token="client-token",
        idempotency_key="same-key",
        request={"question": "one"},
    )
    assert not repeated
    same, repeated = jobs.admit(
        operation="answer",
        session_id="session-one",
        client_token="client-token",
        idempotency_key="same-key",
        request={"question": "one"},
    )
    assert repeated and same == first
    try:
        jobs.admit(
            operation="answer",
            session_id="session-one",
            client_token="client-token",
            idempotency_key="same-key",
            request={"question": "two"},
        )
    except LifecycleError as exc:
        assert exc.status == 409
        assert exc.code == "idempotency_conflict"
    else:
        raise AssertionError("Expected idempotency conflict")


def test_answer_capacity_is_bounded_and_slots_release_after_completion():
    jobs = JobManager()
    admitted = []
    for number in range(4):
        job_id, repeated = jobs.admit(
            operation="answer",
            session_id=f"session-{number}",
            client_token="client-token",
            idempotency_key=f"key-{number}",
            request={"number": number},
        )
        assert not repeated
        admitted.append(job_id)
    try:
        jobs.admit(
            operation="answer",
            session_id="session-five",
            client_token="client-token",
            idempotency_key="key-five",
            request={"number": 5},
        )
    except LifecycleError as exc:
        assert exc.status == 429
        assert exc.code == "busy"
    else:
        raise AssertionError("Expected answer capacity limit")

    jobs.complete(admitted[0], state="success", result={"answer": "ok"})
    released, repeated = jobs.admit(
        operation="answer",
        session_id="session-six",
        client_token="client-token",
        idempotency_key="key-six",
        request={"number": 6},
    )
    assert not repeated
    assert released


def test_session_expiry_requires_new_session_credentials():
    sessions = SessionManager(timeout_seconds=0.01)
    created = sessions.create("client-token")
    time.sleep(0.02)
    try:
        sessions.authorize(created.id, created.credential, "client-token")
    except LifecycleError as exc:
        assert exc.status == 403
        assert exc.code == "invalid_session_credential"
    else:
        raise AssertionError("Expired session credentials must be rejected")


def test_create_session_exposes_and_purges_expired_sessions():
    sessions = SessionManager(timeout_seconds=0.01)
    jobs = JobManager()
    first = sessions.create("client-token")
    job_id, _ = jobs.admit(
        operation="answer",
        session_id=first.id,
        client_token="client-token",
        idempotency_key="expiring-session-job",
        request={"question": "one"},
    )
    callback_cancelled = []
    jobs._jobs[job_id].cancel = lambda: callback_cancelled.append(True) or True
    time.sleep(0.02)
    expired = sessions.expire()
    assert expired == {first.id}
    jobs.cancel_session_jobs(expired)
    assert callback_cancelled == [True]
    try:
        sessions.authorize(first.id, first.credential, "client-token")
    except LifecycleError as exc:
        assert exc.status == 403
    else:
        raise AssertionError("Expired session must be rejected")


def test_completed_answer_slot_and_expiration_cleanup():
    jobs = JobManager()
    job_id, repeated = jobs.admit(
        operation="answer",
        session_id="session-one",
        client_token="client-token",
        idempotency_key="expiring-key",
        request={"question": "one"},
    )
    assert not repeated
    jobs.complete(job_id, state="success", result={"answer": "ok"})
    record = jobs.get(job_id)
    assert record.state == "success"
    jobs._jobs[job_id].completed_at = time.monotonic() - RESULT_RETENTION_SECONDS - 1
    jobs.expire()
    try:
        jobs.get(job_id)
    except LifecycleError as exc:
        assert exc.status == 410
        assert exc.code == "result_expired"
    else:
        raise AssertionError("Expected expired result")


def test_index_and_model_load_slots_are_released_once():
    jobs = JobManager()
    index_id, _ = jobs.admit(
        operation="index-build",
        session_id="session-one",
        client_token="client-token",
        idempotency_key="index-key",
        request={"repository_id": "repository-one"},
    )
    model_id, _ = jobs.admit(
        operation="model-load",
        session_id="session-one",
        client_token="client-token",
        idempotency_key="model-key",
        request={"model": "phi4"},
    )
    jobs.complete(index_id, state="success", result={"generation": "one"})
    jobs.complete(model_id, state="cancelled", error={"code": "cancelled", "message": "Stopped."})

    for operation, key, request in (
        ("index-build", "index-key-two", {"repository_id": "repository-two"}),
        ("model-load", "model-key-two", {"model": "qwen"}),
    ):
        job_id, repeated = jobs.admit(
            operation=operation,
            session_id="session-one",
            client_token="client-token",
            idempotency_key=key,
            request=request,
        )
        assert not repeated
        assert job_id


def test_completed_answer_is_not_discarded_when_cancel_callback_rejects_it():
    jobs = JobManager()
    job_id, _ = jobs.admit(
        operation="answer",
        session_id="session-one",
        client_token="client-token",
        idempotency_key="race-key",
        request={"question": "one"},
    )
    jobs._jobs[job_id].cancel = lambda: False
    cancelled = jobs.set_cancel(job_id)
    assert cancelled.state == "running"
    jobs.complete(job_id, state="success", result={"answer": "already complete"})
    cancelled = jobs.get(job_id)
    assert cancelled.state == "success"
    assert cancelled.result == {"answer": "already complete"}


def test_explicit_cancel_before_callback_is_pending():
    jobs = JobManager()
    job_id, _ = jobs.admit(
        operation="answer",
        session_id="session-one",
        client_token="client-token",
        idempotency_key="pending-cancel",
        request={"question": "one"},
    )
    cancelled = jobs.set_cancel(job_id)
    assert cancelled.cancellation_requested is True
    callback_cancelled = []
    pending = jobs.attach_answer_worker(
        job_id,
        cancel=lambda: callback_cancelled.append(True) or True,
        heartbeat=lambda: None,
    )
    assert pending is True
    assert jobs._jobs[job_id].heartbeat_worker is not None
    assert callback_cancelled == []


@pytest.mark.parametrize("operation", ["index-build", "model-load"])
def test_non_answer_cancel_callback_registration_preserves_pending_cancel(operation):
    jobs = JobManager()
    request = (
        {"repository_id": "repository-one"} if operation == "index-build" else {"model": "qwen"}
    )
    job_id, _ = jobs.admit(
        operation=operation,
        session_id="session-one",
        client_token="client-token",
        idempotency_key=f"{operation}-pending-cancel",
        request=request,
    )
    assert jobs.set_cancel(job_id).cancellation_requested is True
    callback_cancelled = []

    pending = jobs.attach_cancel_callback(
        job_id,
        operation=operation,
        cancel=lambda: callback_cancelled.append(True) or True,
    )

    assert pending is True
    assert jobs._jobs[job_id].cancel is not None
    if pending:
        jobs._jobs[job_id].cancel()
    assert callback_cancelled == [True]
