from __future__ import annotations

import os
import time
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from rag_repo.api.auth import generate_token, write_verifier_file
from rag_repo.api.lifecycle import RESULT_RETENTION_SECONDS, JobManager
from rag_repo.api.server import ClientAuthenticator, create_app

os.environ.setdefault(
    "RAG_API_ALLOWED_HOSTS",
    "api,localhost,127.0.0.1,testclient,testserver",
)
from rag_repo.api.services import APIServiceError, ModelLoadTimeout, RAGServices


class FakeService:
    def __init__(self):
        self.answer_started = Event()
        self.answer_cancelled = Event()
        self.index_started = Event()
        self.index_cancelled = Event()
        self.model_load_started = Event()
        self.model_load_cancelled = Event()
        self.model_load_error = None

    def list_repositories(self):
        return {
            "repositories": [
                {
                    "id": "repository-one",
                    "label": "repository-one",
                    "available": True,
                    "index": {"state": "ready", "current": True, "generation": "generation-one"},
                }
            ],
            "all": True,
        }

    def published_generations(self):
        return {"repository-one": "generation-one"}

    def list_models(self):
        return {
            "configured": ["qwen2.5-coder:latest"],
            "installed": ["qwen2.5-coder:latest"],
            "error": None,
            "allocations": {},
        }

    def create_answer_job(self, request, session):
        raise AssertionError("unused")

    def repository_by_id(self, repository_id):
        if repository_id != "repository-one":
            raise ValueError("Unknown or inaccessible repository.")
        return SimpleNamespace(identity="repository-one")

    def validate_model_for_load(self, model):
        if model != "qwen2.5-coder:latest":
            raise ValueError("The model is not configured.")

    def load_model(self, model, cancelled=None):
        self.validate_model_for_load(model)
        self.model_load_started.set()
        if cancelled is not None and cancelled.is_set():
            self.model_load_cancelled.set()
            raise RuntimeError("Model load cancelled.")
        if self.model_load_error:
            raise RuntimeError(self.model_load_error)
        return {"model": model, "state": "load_request_completed"}

    def build_index_job(self, repository_id, progress, cancelled):
        self.index_started.set()
        progress.update({"phase": "Scanning", "completed": 1, "total": 3})
        if cancelled.wait(0.05):
            self.index_cancelled.set()
            raise RuntimeError("Index build cancelled.")
        return {"repository_id": repository_id, "generation": "generation-one"}

    def prepare_answer(self, **payload):
        self.answer_started.set()
        worker = FakeAnswerWorker(self.answer_cancelled)
        return SimpleNamespace(
            worker=worker,
            loaded=[],
            generations=[("repository-one", "generation-one")],
            scope_label="repository-one",
            question=payload["question"],
            method=payload["method"],
            model=payload["model"],
        )

    def serialize_answer(self, prepared, answer_result):
        return {
            "attribution": {
                "question": prepared.question,
                "model": prepared.model,
                "method": prepared.method,
                "repository_scope": prepared.scope_label,
            },
            "answer": "Answer",
            "sources": [],
            "details": {},
            "evidence_numbers": [],
            "incomplete_source_numbers": [],
            "warnings": [],
            "timings": {"total": 0.01},
        }


class FakeAnswerWorker:
    def __init__(self, cancelled_event):
        self.cancelled_event = cancelled_event
        self._done = Event()
        self._done.set()

    def start(self):
        return None

    def add_done_callback(self, callback):
        if self._done.is_set():
            callback()

    def cancel(self):
        self.cancelled_event.set()
        return True

    def cancelled(self):
        return self.cancelled_event.is_set()

    def heartbeat(self):
        return None

    def outcome(self):
        if self.cancelled_event.is_set():
            return True, None, None
        return (
            True,
            SimpleNamespace(
                stale=False,
                answer="Answer",
                sources=[],
                details={},
                evidence_numbers=[],
                incomplete_source_numbers=[],
                timings={"total": 0.01},
            ),
            None,
        )

    def snapshot(self):
        return SimpleNamespace(
            phase="Retrieval",
            started=0.0,
            elapsed=0.01,
            details={},
            timings={},
        )


def test_authenticator_caches_only_successful_verifications(monkeypatch):
    attempts = []

    def verify(token, verifier):
        attempts.append((token, verifier))
        return token == "valid"

    monkeypatch.setattr("rag_repo.api.server.verify_token", verify)
    auth = ClientAuthenticator({"verifier"})
    assert auth.authorize("valid")
    assert auth.authorize("valid")
    assert not auth.authorize("invalid")
    assert not auth.authorize("invalid")
    assert attempts == [
        ("valid", "verifier"),
        ("invalid", "verifier"),
        ("invalid", "verifier"),
    ]


def test_authenticator_limits_concurrent_expensive_verification(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from rag_repo.api.lifecycle import LifecycleError

    entered = Barrier(5)
    release = Event()

    def verify(_token, _verifier):
        entered.wait(timeout=5)
        assert release.wait(timeout=5)
        return False

    monkeypatch.setattr("rag_repo.api.server.verify_token", verify)
    auth = ClientAuthenticator({"verifier"})
    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [executor.submit(auth.authorize, f"invalid-{index}") for index in range(4)]
        try:
            entered.wait(timeout=5)
            with pytest.raises(LifecycleError) as error:
                auth.authorize("another-invalid")
            assert error.value.status == 429
        finally:
            release.set()
        assert all(not future.result(timeout=5) for future in futures)


def test_session_requires_bearer_token():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)

    unauthorized = client.post("/v1/sessions")
    assert unauthorized.status_code == 401
    assert unauthorized.json()["error"]["code"] == "invalid_client_token"


def test_invalid_direct_client_token_fails_closed(monkeypatch):
    monkeypatch.delenv("RAG_API_TOKENS_FILE", raising=False)
    monkeypatch.setenv("RAG_API_CLIENT_TOKENS", "weak-token")
    client = TestClient(create_app(FakeService()))

    assert client.get("/v1/health").status_code == 503
    response = client.post("/v1/sessions", headers={"Authorization": "Bearer weak-token"})
    assert response.status_code == 401


def test_generated_direct_client_token_authenticates(monkeypatch):
    token = generate_token()
    monkeypatch.delenv("RAG_API_TOKENS_FILE", raising=False)
    monkeypatch.setenv("RAG_API_CLIENT_TOKENS", token)
    client = TestClient(create_app(FakeService()))

    assert client.get("/v1/health").status_code == 200
    response = client.post("/v1/sessions", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 201


def test_file_backed_client_token_authenticates(tmp_path, monkeypatch):
    token = generate_token()
    credential_file = tmp_path / "api_tokens.json"
    write_verifier_file(credential_file, [token])
    monkeypatch.setenv("RAG_API_TOKENS_FILE", str(credential_file))
    monkeypatch.delenv("RAG_API_CLIENT_TOKENS", raising=False)
    client = TestClient(create_app(FakeService()))

    assert client.get("/v1/health").status_code == 200
    response = client.post("/v1/sessions", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 201


def test_legacy_client_verifiers_fail_closed_with_recovery_in_logs(tmp_path, monkeypatch, caplog):
    credential_file = tmp_path / "api_tokens.json"
    write_verifier_file(credential_file, [])
    credential_file.write_text('{"verifiers":["' + "a" * 64 + '"]}', encoding="ascii")
    monkeypatch.setenv("RAG_API_TOKENS_FILE", str(credential_file))
    monkeypatch.delenv("RAG_API_CLIENT_TOKENS", raising=False)
    client = TestClient(create_app(FakeService()))

    assert client.get("/v1/health").status_code == 503
    assert "Legacy SHA-256" in caplog.text
    assert "reprovision" in caplog.text


def test_session_and_repository_contract():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token"}

    created = client.post("/v1/sessions", headers=headers)
    assert created.status_code == 201
    body = created.json()
    assert body["session_id"]
    assert body["session_credential"]
    session_headers = {
        **headers,
        "X-Session-ID": body["session_id"],
        "X-Session-Credential": body["session_credential"],
    }

    repositories = client.get("/v1/repositories", headers=session_headers)
    assert repositories.status_code == 200
    assert repositories.json()["repositories"][0]["id"] == "repository-one"


def test_authenticated_client_cannot_reuse_another_clients_session():
    client = TestClient(create_app(FakeService(), client_tokens={"client-one", "client-two"}))
    created = client.post("/v1/sessions", headers={"Authorization": "Bearer client-one"})
    assert created.status_code == 201
    headers = {
        "Authorization": "Bearer client-one",
        "X-Session-ID": created.json()["session_id"],
        "X-Session-Credential": created.json()["session_credential"],
    }
    assert client.get("/v1/repositories", headers=headers).status_code == 200
    headers["Authorization"] = "Bearer client-two"
    assert client.get("/v1/repositories", headers=headers).status_code == 403


@pytest.mark.parametrize("error_type", [OSError, ValueError])
def test_repository_discovery_redacts_internal_error(tmp_path, monkeypatch, caplog, error_type):
    def fail_discovery(*_args, **_kwargs):
        raise error_type("sensitive internal path")

    monkeypatch.setattr("rag_repo.api.services.repository_scope", fail_discovery)
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=tmp_path / "index",
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    client = TestClient(create_app(service, client_tokens={"test-token"}))
    response = client.get("/v1/repositories", headers=_authorized_headers(client))

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "repository_unavailable"
    assert response.json()["error"]["message"] == "Repository configuration unavailable."
    assert "sensitive internal path" not in response.text
    assert "sensitive internal path" in caplog.text


def test_job_requires_session_credential():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    response = client.post(
        "/v1/answer-jobs",
        headers={"Authorization": "Bearer test-token"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "invalid_session_credential"


def test_answer_submission_requires_idempotency_key():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token"}
    created = client.post("/v1/sessions", headers=headers)
    session_headers = {
        **headers,
        "X-Session-ID": created.json()["session_id"],
        "X-Session-Credential": created.json()["session_credential"],
    }
    response = client.post(
        "/v1/answer-jobs",
        headers=session_headers,
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_idempotency_key"


def test_request_and_answer_size_limits():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    oversized = client.post(
        "/v1/sessions",
        headers={"Authorization": "Bearer test-token", "Content-Length": str(64 * 1024 + 1)},
        content=b"{" + (b"x" * (64 * 1024)),
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "request_too_large"

    headers = _authorized_headers(client)
    too_long = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "too-long"},
        json={
            "question": "x" * 2001,
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    assert too_long.status_code == 422
    assert too_long.json()["error"]["code"] == "invalid_input"


def test_chunked_and_unbounded_body_rejected():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)

    chunked = client.post(
        "/v1/sessions",
        headers={
            "Authorization": "Bearer test-token",
            "Transfer-Encoding": "chunked",
        },
        content=b"{}",
    )
    assert chunked.status_code == 413
    assert chunked.json()["error"]["code"] == "request_too_large"


def test_model_load_backend_failure_is_a_failed_job():
    service = FakeService()
    service.model_load_error = "deterministic load failure"
    app = create_app(service, client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    submitted = client.post(
        "/v1/model-load-jobs",
        headers={**headers, "Idempotency-Key": "model-failure"},
        json={"model": "qwen2.5-coder:latest"},
    )
    assert submitted.status_code == 202
    terminal = client.get(f"/v1/jobs/{submitted.json()['id']}", headers=headers)
    assert terminal.status_code == 200
    assert terminal.json()["state"] == "failure"
    assert terminal.json()["error"]["code"] == "model_error"


def test_answer_request_rejects_duplicate_or_nonstandard_json():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    for raw in (
        b'{"question":"one","question":"two","repository_scope":"repository-one","model":"qwen2.5-coder:latest","method":"Semantic"}',
        b'{"question":"one","repository_scope":"repository-one","model":"qwen2.5-coder:latest","method":"Semantic","extra":NaN}',
    ):
        response = client.post(
            "/v1/answer-jobs",
            content=raw,
            headers={
                **headers,
                "Idempotency-Key": "strict-json",
                "Content-Type": "application/json",
            },
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "invalid_input"


def test_answer_request_rejects_unknown_fields():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "unknown-field"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
            "unknown": True,
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_answer_request_rejects_removed_general_mode():
    client = TestClient(create_app(FakeService(), client_tokens={"test-token"}))
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "removed-general"},
        json={
            "question": "Hello",
            "repository_scope": "none",
            "model": "qwen2.5-coder:latest",
            "method": "General",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_host_and_origin_rejection():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = {"Authorization": "Bearer test-token", "Host": "example.com"}
    response = client.post("/v1/sessions", headers=headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "invalid_host"

    origin_response = client.post(
        "/v1/sessions",
        headers={
            "Authorization": "Bearer test-token",
            "Origin": "https://example.com",
        },
    )
    assert origin_response.status_code == 403
    assert origin_response.json()["error"]["code"] == "invalid_origin"


def test_answer_replay_does_not_revalidate_live_state():
    class ReplayService(FakeService):
        def repository_by_id(self, repository_id):
            raise AssertionError("an idempotent replay must not revalidate live state")

    service = ReplayService()
    jobs = JobManager()
    app = create_app(service, client_tokens={"test-token"}, jobs=jobs)
    client = TestClient(app)
    auth = {"Authorization": "Bearer test-token"}
    created = client.post("/v1/sessions", headers=auth)
    session_id = created.json()["session_id"]
    session_headers = {
        **auth,
        "X-Session-ID": session_id,
        "X-Session-Credential": created.json()["session_credential"],
    }
    payload = {
        "question": "How does this work?",
        "repository_scope": "repository-one",
        "model": "qwen2.5-coder:latest",
        "method": "Semantic",
    }
    jobs.admit(
        operation="answer",
        session_id=session_id,
        client_token="test-token",
        idempotency_key="stable-answer-key",
        request=payload,
    )
    response = client.post(
        "/v1/answer-jobs",
        headers={**session_headers, "Idempotency-Key": "stable-answer-key"},
        json=payload,
    )
    assert response.status_code == 200
    assert response.json()["operation"] == "answer"


def _authorized_headers(client):
    auth = {"Authorization": "Bearer test-token"}
    created = client.post("/v1/sessions", headers=auth)
    assert created.status_code == 201
    body = created.json()
    return {
        **auth,
        "X-Session-ID": body["session_id"],
        "X-Session-Credential": body["session_credential"],
    }


def test_mermaid_render_requires_session_and_returns_png(monkeypatch):
    seen = []

    async def render(source):
        seen.append(source)
        return b"\x89PNG\r\n\x1a\nexample"

    monkeypatch.setattr("rag_repo.api.server.render_mermaid_png", render)
    client = TestClient(create_app(FakeService(), client_tokens={"test-token"}))
    payload = {"source": "flowchart LR\n A --> B"}
    assert client.post("/v1/mermaid-renders", json=payload).status_code == 401
    response = client.post("/v1/mermaid-renders", headers=_authorized_headers(client), json=payload)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content == b"\x89PNG\r\n\x1a\nexample"
    assert seen == [payload["source"]]


def test_mermaid_render_rejects_oversized_utf8_before_renderer(monkeypatch):
    async def render(_source):
        pytest.fail("oversized source reached renderer")

    monkeypatch.setattr("rag_repo.api.server.render_mermaid_png", render)
    client = TestClient(create_app(FakeService(), client_tokens={"test-token"}))
    response = client.post(
        "/v1/mermaid-renders",
        headers=_authorized_headers(client),
        json={"source": "é" * 2049},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "invalid_input"


def test_mermaid_render_reports_unavailable_renderer(monkeypatch):
    async def render(_source):
        raise OSError("renderer unavailable")

    monkeypatch.setattr("rag_repo.api.server.render_mermaid_png", render)
    client = TestClient(create_app(FakeService(), client_tokens={"test-token"}))
    response = client.post(
        "/v1/mermaid-renders",
        headers=_authorized_headers(client),
        json={"source": "flowchart LR\n A --> B"},
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "renderer_unavailable"


def test_mermaid_render_cancels_worker_when_client_disconnects(monkeypatch):
    import asyncio

    cancelled = Event()

    async def render(_source):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def disconnected(_request):
        return True

    monkeypatch.setattr("rag_repo.api.server.render_mermaid_png", render)
    monkeypatch.setattr("fastapi.Request.is_disconnected", disconnected)
    client = TestClient(create_app(FakeService(), client_tokens={"test-token"}))
    response = client.post(
        "/v1/mermaid-renders",
        headers=_authorized_headers(client),
        json={"source": "flowchart LR\n A --> B"},
    )
    assert response.status_code == 499
    assert cancelled.is_set()


def test_answer_index_and_model_load_jobs_support_success_cancellation_and_failure():
    service = FakeService()
    app = create_app(service, client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)

    answer = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "answer-one"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    assert answer.status_code == 202
    assert answer.json()["progress"]["generations"] == [["repository-one", "generation-one"]]
    answer_id = answer.json()["id"]
    cancelled = client.post(
        f"/v1/jobs/{answer_id}/cancel",
        headers=headers,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["state"] in {"success", "cancelling", "cancelled"}

    index = client.post(
        "/v1/repositories/repository-one/index-jobs",
        headers={**headers, "Idempotency-Key": "index-one"},
    )
    assert index.status_code == 202
    index_id = index.json()["id"]
    index_cancel = client.post(
        f"/v1/jobs/{index_id}/cancel",
        headers=headers,
    )
    assert index_cancel.status_code == 200

    model = client.post(
        "/v1/model-load-jobs",
        headers={**headers, "Idempotency-Key": "model-one"},
        json={"model": "qwen2.5-coder:latest"},
    )
    assert model.status_code == 202
    model_id = model.json()["id"]
    model_status = client.get(f"/v1/jobs/{model_id}", headers=headers)
    assert model_status.status_code == 200
    assert model_status.json()["operation"] == "model-load"

    invalid_model = client.post(
        "/v1/model-load-jobs",
        headers={**headers, "Idempotency-Key": "model-invalid"},
        json={"model": "not-configured"},
    )
    assert invalid_model.status_code == 202
    invalid_job = client.get(
        f"/v1/jobs/{invalid_model.json()['id']}",
        headers=headers,
    )
    assert invalid_job.status_code == 200
    assert invalid_job.json()["state"] == "failure"
    assert invalid_job.json()["error"]["code"] == "model_error"

    unknown_index = client.post(
        "/v1/repositories/unknown/index-jobs",
        headers={**headers, "Idempotency-Key": "index-unknown"},
    )
    assert unknown_index.status_code == 202
    unknown_job = client.get(
        f"/v1/jobs/{unknown_index.json()['id']}",
        headers=headers,
    )
    assert unknown_job.status_code == 200
    assert unknown_job.json()["state"] == "failure"
    assert unknown_job.json()["error"]["code"] == "unknown_repository"


def test_unknown_answer_releases_job_slot():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "unknown-answer"},
        json={
            "question": "How does this work?",
            "repository_scope": "unknown",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    assert response.status_code == 202
    job_id = response.json()["id"]
    terminal = client.get(f"/v1/jobs/{job_id}", headers=headers)
    assert terminal.status_code == 200
    assert terminal.json()["state"] == "failure"
    assert terminal.json()["error"]["code"] == "unknown_repository"
    retry = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "answer-after-failure"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    assert retry.status_code == 202


def test_answer_startup_exception_details_are_not_exposed():
    class FailingService(FakeService):
        def prepare_answer(self, **_payload):
            raise RuntimeError("sensitive internal exception detail")

    app = create_app(FailingService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "answer-startup-error"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    job = client.get(f"/v1/jobs/{response.json()['id']}", headers=headers)

    assert response.status_code == 202
    assert job.status_code == 200
    assert job.json()["error"]["message"] == "Answer request failed."
    assert "sensitive internal exception detail" not in job.text


def test_answer_completion_does_not_depend_on_a_separate_observer_thread(monkeypatch):
    monkeypatch.setattr(
        "rag_repo.api.server.Thread",
        lambda *args, **kwargs: pytest.fail("answer completion must not start another thread"),
    )
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "no-observer-thread"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    assert response.status_code == 202
    status = client.get(f"/v1/jobs/{response.json()['id']}", headers=headers)
    assert status.json()["state"] == "success"


@pytest.mark.parametrize("cleanup_thread_start_fails", [False, True])
def test_partial_answer_start_cleanup_is_bounded_and_releases_capacity(
    monkeypatch, cleanup_thread_start_fails
):
    class NeverDone:
        def wait(self, timeout=None):
            return False

        def is_set(self):
            return False

    class PartialWorker:
        def __init__(self):
            self._started = False
            self._done = NeverDone()
            self.cancelled = False

        def start(self):
            self._started = True
            raise RuntimeError("partial thread startup failure")

        def cancel(self):
            self.cancelled = True
            return True

        def heartbeat(self):
            return None

        def snapshot(self):
            return SimpleNamespace(
                phase="Stopping",
                started=0.0,
                details={},
                timings={},
            )

    worker = PartialWorker()

    class PartialStartService(FakeService):
        def prepare_answer(self, **payload):
            return SimpleNamespace(
                worker=worker,
                loaded=[],
                generations=[("repository-one", "generation-one")],
                scope_label="repository-one",
                question=payload["question"],
                method=payload["method"],
                model=payload["model"],
            )

    if cleanup_thread_start_fails:

        class FailedCleanupThread:
            def __init__(self, **_kwargs):
                pass

            def start(self):
                raise RuntimeError("thread capacity exhausted")

        monkeypatch.setattr("rag_repo.api.server.Thread", FailedCleanupThread)

    monkeypatch.setattr("rag_repo.api.server.ANSWER_STARTUP_CLEANUP_SECONDS", 0.01, raising=False)
    app = create_app(PartialStartService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "partial-start"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    assert response.status_code == 202
    assert response.json()["progress"]["startup_error"] == "Answer startup failed."
    job_id = response.json()["id"]
    assert worker.cancelled

    deadline = time.monotonic() + 1
    terminal = None
    while time.monotonic() < deadline:
        terminal = client.get(f"/v1/jobs/{job_id}", headers=headers)
        if terminal.json()["state"] != "cancelling":
            break
        time.sleep(0.01)

    assert terminal is not None
    assert terminal.json()["state"] == "failure"
    assert terminal.json()["error"]["code"] == "answer_cleanup_timeout"
    assert app.state.jobs._answer_count == 0


@pytest.mark.parametrize("deadline_expired", [False, True])
def test_published_index_wins_user_cancel_but_not_expired_deadline(
    tmp_path, monkeypatch, deadline_expired
):
    if deadline_expired:

        class ImmediateTimer:
            def __init__(self, _interval, callback):
                self.callback = callback
                self.daemon = False

            def start(self):
                self.callback()

            def cancel(self):
                return None

        monkeypatch.setattr("rag_repo.api.server.Timer", ImmediateTimer)

    class PublishThenReturnService(FakeService):
        def __init__(self):
            super().__init__()
            self.index_dir = tmp_path / "indexes"
            self.repository = SimpleNamespace(
                identity="repository-one",
                label="repository-one",
                available=True,
                path=tmp_path / "repository",
            )
            self.published = Event()
            self.allow_return = Event()

        def repository_by_id(self, repository_id):
            if repository_id != self.repository.identity:
                raise ValueError("Unknown or inaccessible repository.")
            return self.repository

        def discover(self):
            return [self.repository], True, {self.repository.identity: self.repository.label}

        def build_index_job(self, repository_id, progress, cancelled):
            generation = "a" * 32
            generation_dir = self.index_dir / generation
            generation_dir.mkdir(parents=True)
            (self.index_dir / "current").write_text(generation, encoding="ascii")
            self.published.set()
            assert self.allow_return.wait(5)
            return {"repository_id": repository_id, "generation": generation}

    service = PublishThenReturnService()
    app = create_app(service, client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    submitted = client.post(
        "/v1/repositories/repository-one/index-jobs",
        headers={**headers, "Idempotency-Key": "published-index"},
    )
    assert submitted.status_code == 202
    job_id = submitted.json()["id"]
    assert service.published.wait(5)

    if not deadline_expired:
        cancelled = client.post(f"/v1/jobs/{job_id}/cancel", headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.json()["state"] == "cancelling"
    service.allow_return.set()
    deadline = time.monotonic() + 5
    terminal = None
    while time.monotonic() < deadline:
        terminal = client.get(f"/v1/jobs/{job_id}", headers=headers)
        if terminal.json()["state"] not in {"running", "cancelling"}:
            break
        time.sleep(0.01)

    assert terminal is not None
    if deadline_expired:
        assert terminal.json()["state"] == "failure"
        assert terminal.json()["error"]["code"] == "index_build_timeout"
    else:
        assert terminal.json()["state"] == "success"
        assert terminal.json()["result"]["generation"] == "a" * 32


def test_answer_route_rechecks_generation_under_short_publish_lock():
    import rag_repo.core.indexing as indexing

    class RacingService(FakeService):
        current_generation = "generation-one"
        verified_without_lock = False
        serialized_without_lock = False
        checked_with_lock = False

        def prepare_answer(self, **payload):
            return SimpleNamespace(
                worker=FakeAnswerWorker(Event()),
                loaded=[],
                generations=[("repository-one", "generation-one")],
                scope_label=payload["repository_scope"],
                question=payload["question"],
                method=payload["method"],
                model=payload["model"],
            )

        def verify_pinned_answer(self, prepared):
            self.verified_without_lock = not indexing.INDEX_PUBLISH_LOCK._is_owned()

        def serialize_answer(self, prepared, answer_result):
            self.serialized_without_lock = not indexing.INDEX_PUBLISH_LOCK._is_owned()
            self.current_generation = "generation-two"
            return {"answer": "Answer", "sources": []}

        def verify_pinned_generations(self, prepared):
            self.checked_with_lock = indexing.INDEX_PUBLISH_LOCK._is_owned()
            if self.current_generation != dict(prepared.generations)["repository-one"]:
                raise APIServiceError("The repository index changed.")

    service = RacingService()
    app = create_app(service, client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "answer-generation-publication-race"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )

    assert response.status_code == 202
    status = client.get(f"/v1/jobs/{response.json()['id']}", headers=headers)
    assert status.json()["state"] == "failure"
    assert status.json()["error"]["message"] == "The repository index changed."
    assert service.verified_without_lock
    assert service.serialized_without_lock
    assert service.checked_with_lock


def test_index_build_status_reports_global_activity_without_repository_scan():
    class NoRepositoryScanService(FakeService):
        def list_repositories(self):
            raise AssertionError("Index activity status must not scan repositories.")

    service = NoRepositoryScanService()
    app = create_app(service, client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    inactive = client.get("/v1/index-build-status", headers=headers)
    assert inactive.status_code == 200
    assert inactive.json() == {"index_build_active": False, "progress": None}

    job_id, _ = app.state.jobs.admit(
        operation="index-build",
        session_id=headers["X-Session-ID"],
        client_token="test-token",
        idempotency_key="global-index-status",
        request={"repository_id": "repository-one"},
    )
    app.state.jobs.set_progress(
        job_id,
        {
            "repository_label": "Managed - Repository One",
            "phase": "Embedding",
            "completed": 2,
            "total": 5,
            "elapsed": 3.1,
            "skipped": ["private/path.txt"],
        },
    )
    active = client.get("/v1/index-build-status", headers=headers)
    assert active.status_code == 200
    assert active.json() == {
        "index_build_active": True,
        "progress": {
            "state": "running",
            "repository_label": "Managed - Repository One",
            "phase": "Embedding",
            "completed": 2,
            "total": 5,
            "elapsed": 3.1,
        },
    }
    app.state.jobs.complete(job_id, state="success", result={"generation": "unchanged"})

    unauthorized = client.get("/v1/index-build-status")
    assert unauthorized.status_code == 401


def test_model_load_timeout_uses_distinct_terminal_error():
    class TimeoutService(FakeService):
        def load_model(self, model, cancelled=None):
            raise ModelLoadTimeout("Ollama model load exceeded its 120-second deadline.")

    app = create_app(TimeoutService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/model-load-jobs",
        headers={**headers, "Idempotency-Key": "model-timeout"},
        json={"model": "qwen2.5-coder:latest"},
    )
    job = client.get(f"/v1/jobs/{response.json()['id']}", headers=headers).json()

    assert response.status_code == 202
    assert job["state"] == "failure"
    assert job["error"]["code"] == "model_timeout"


def test_index_snapshot_status_is_session_authenticated():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.get("/v1/index-snapshot-status", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"repository_generations": {"repository-one": "generation-one"}}

    unauthorized = client.get("/v1/index-snapshot-status")
    assert unauthorized.status_code == 401
    openapi = client.get("/openapi.json").json()
    schema = openapi["components"]["schemas"]["IndexSnapshotStatusResponse"]
    response_schema = openapi["paths"]["/v1/index-snapshot-status"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    assert response_schema["$ref"] == "#/components/schemas/IndexSnapshotStatusResponse"
    generation_schema = schema["properties"]["repository_generations"]
    assert generation_schema["type"] == "object"
    assert generation_schema["additionalProperties"]["anyOf"] == [
        {"type": "string"},
        {"type": "null"},
    ]


def test_answer_job_progress_polls_preserve_pinned_generations():
    class PendingAnswerWorker:
        def __init__(self):
            self._done = Event()
            self.cancelled_event = Event()

        def start(self):
            return None

        def add_done_callback(self, callback):
            self.callback = callback

        def snapshot(self):
            return SimpleNamespace(
                phase="Retrieval",
                started=0.0,
                details={},
                timings={},
            )

        def outcome(self):
            return False, None, None

        def cancelled(self):
            return self.cancelled_event.is_set()

        def heartbeat(self):
            return None

        def cancel(self):
            self.cancelled_event.set()
            return True

    class PendingAnswerService(FakeService):
        def prepare_answer(self, **payload):
            return SimpleNamespace(
                worker=PendingAnswerWorker(),
                loaded=[],
                generations=[("repository-one", "generation-one")],
                scope_label=payload["repository_scope"],
                question=payload["question"],
                method=payload["method"],
                model=payload["model"],
            )

    app = create_app(PendingAnswerService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    submitted = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "answer-progress-generation-poll"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    job_id = submitted.json()["id"]
    assert submitted.json()["progress"]["generations"] == [["repository-one", "generation-one"]]

    polled = client.get(f"/v1/jobs/{job_id}", headers=headers)
    assert polled.status_code == 200
    assert polled.json()["state"] == "running"
    assert polled.json()["progress"]["generations"] == [["repository-one", "generation-one"]]
    app.state.jobs.complete(
        job_id,
        state="cancelled",
        error={"code": "cancelled", "message": "Test cleanup."},
    )


@pytest.mark.parametrize("operation", ["index", "model-load"])
def test_job_thread_start_failure_releases_capacity(monkeypatch, operation):
    import threading

    real_thread = threading.Thread
    failing_name = "repository-index-build" if operation == "index" else "repository-model-load"

    class SelectiveThread:
        def __init__(self, *, target, daemon, name):
            self.thread = real_thread(target=target, daemon=daemon, name=name)

        def start(self):
            if self.thread.name == failing_name:
                raise RuntimeError("synthetic thread-start failure")
            self.thread.start()

    monkeypatch.setattr("rag_repo.api.server.Thread", SelectiveThread)
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    if operation == "index":
        response = client.post(
            "/v1/repositories/repository-one/index-jobs",
            headers={**headers, "Idempotency-Key": "thread-start-index"},
        )
        expected_code = "index_build_failed"

        def count():
            return app.state.jobs._index_count

    else:
        response = client.post(
            "/v1/model-load-jobs",
            headers={**headers, "Idempotency-Key": "thread-start-model"},
            json={"model": "qwen2.5-coder:latest"},
        )
        expected_code = "model_error"

        def count():
            return app.state.jobs._model_load_count

    assert response.status_code == 202
    assert response.json()["state"] == "failure"
    assert response.json()["error"]["code"] == expected_code
    assert count() == 0


def test_index_build_deadline_has_timeout_error_not_user_cancellation(monkeypatch):
    class ImmediateTimer:
        def __init__(self, _interval, callback):
            self.callback = callback
            self.daemon = False

        def start(self):
            self.callback()

        def cancel(self):
            return None

    monkeypatch.setattr("rag_repo.api.server.Timer", ImmediateTimer)
    service = FakeService()
    app = create_app(service, client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    response = client.post(
        "/v1/repositories/repository-one/index-jobs",
        headers={**headers, "Idempotency-Key": "index-build-deadline"},
    )
    job = client.get(f"/v1/jobs/{response.json()['id']}", headers=headers).json()

    assert response.status_code == 202
    assert job["state"] == "failure"
    assert job["error"]["code"] == "index_build_timeout"
    assert service.index_cancelled.is_set()


@pytest.mark.parametrize("operation", ["index-build", "model-load"])
def test_index_and_model_jobs_honor_cancel_before_callback_registration(monkeypatch, operation):
    service = FakeService()
    app = create_app(service, client_tokens={"test-token"})
    client = TestClient(app)
    headers = _authorized_headers(client)
    attach_cancel_callback = app.state.jobs.attach_cancel_callback

    def cancel_before_registration(job_id, *, operation, cancel):
        app.state.jobs.set_cancel(job_id)
        return attach_cancel_callback(
            job_id,
            operation=operation,
            cancel=cancel,
        )

    monkeypatch.setattr(app.state.jobs, "attach_cancel_callback", cancel_before_registration)
    if operation == "index-build":
        response = client.post(
            "/v1/repositories/repository-one/index-jobs",
            headers={**headers, "Idempotency-Key": "cancel-before-index-callback"},
        )
    else:
        response = client.post(
            "/v1/model-load-jobs",
            headers={**headers, "Idempotency-Key": "cancel-before-model-callback"},
            json={"model": "qwen2.5-coder:latest"},
        )

    assert response.status_code == 202
    job_id = response.json()["id"]
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        job = client.get(f"/v1/jobs/{job_id}", headers=headers).json()
        if job["state"] not in {"running", "cancelling"}:
            break
        time.sleep(0.01)

    assert job["state"] == "cancelled"
    if operation == "index-build":
        assert service.index_cancelled.is_set()
    else:
        assert service.model_load_cancelled.is_set()


def test_job_is_not_accessible_from_another_session():
    app = create_app(FakeService(), client_tokens={"test-token"})
    client = TestClient(app)
    first = _authorized_headers(client)
    second_response = client.post(
        "/v1/sessions",
        headers={"Authorization": "Bearer test-token"},
    )
    second_body = second_response.json()
    second = {
        "Authorization": "Bearer test-token",
        "X-Session-ID": second_body["session_id"],
        "X-Session-Credential": second_body["session_credential"],
    }
    answer = client.post(
        "/v1/answer-jobs",
        headers={**first, "Idempotency-Key": "private-answer"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    job_id = answer.json()["id"]
    denied = client.get(f"/v1/jobs/{job_id}", headers=second)
    assert denied.status_code == 404
    assert denied.json()["error"]["code"] == "unknown_job"
    cancelled = client.post(f"/v1/jobs/{job_id}/cancel", headers=second)
    assert cancelled.status_code == 404
    assert cancelled.json()["error"]["code"] == "unknown_job"


def test_new_session_creation_cancels_expired_session_jobs():
    from rag_repo.api.lifecycle import SessionManager

    sessions = SessionManager(timeout_seconds=0.01)
    jobs = JobManager()
    app = create_app(FakeService(), client_tokens={"test-token"}, sessions=sessions, jobs=jobs)
    client = TestClient(app)
    auth = {"Authorization": "Bearer test-token"}
    first = client.post("/v1/sessions", headers=auth)
    assert first.status_code == 201
    first_body = first.json()

    job_id, _ = jobs.admit(
        operation="answer",
        session_id=first_body["session_id"],
        client_token="test-token",
        idempotency_key="expired-session-job",
        request={"question": "one"},
    )
    cancelled = []
    jobs._jobs[job_id].cancel = lambda: cancelled.append(True) or True

    time.sleep(0.02)
    second = client.post("/v1/sessions", headers=auth)
    assert second.status_code == 201
    assert cancelled == [True]
    assert jobs._jobs[job_id].cancellation_requested is True


def test_answer_result_expires_with_explicit_410():
    jobs = JobManager()
    app = create_app(FakeService(), client_tokens={"test-token"}, jobs=jobs)
    client = TestClient(app)
    headers = _authorized_headers(client)
    answer = client.post(
        "/v1/answer-jobs",
        headers={**headers, "Idempotency-Key": "answer-expiring"},
        json={
            "question": "How does this work?",
            "repository_scope": "repository-one",
            "model": "qwen2.5-coder:latest",
            "method": "Semantic",
        },
    )
    job_id = answer.json()["id"]
    record = jobs._jobs[job_id]
    record.completed_at = time.monotonic() - RESULT_RETENTION_SECONDS - 1
    record.state = "success"
    record.result = {"answer": "Answer"}
    response = client.get(f"/v1/jobs/{job_id}", headers=headers)
    assert response.status_code == 410
    assert response.json()["error"]["code"] == "result_expired"
