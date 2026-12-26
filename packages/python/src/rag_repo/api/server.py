"""Versioned local FastAPI contract for Streamlit and future native clients."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock, Thread, Timer
from time import monotonic, perf_counter
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from rag_repo.api.answer_worker import AnswerWorkerBusyError
from rag_repo.api.auth import load_client_verifiers, strict_json_loads, token_verifier, verify_token
from rag_repo.api.lifecycle import (
    JobManager,
    LifecycleError,
    SessionManager,
    client_identifier,
)
from rag_repo.api.mermaid import MAX_SOURCE_BYTES, render_mermaid_png
from rag_repo.api.services import (
    MODEL_LOAD_TIMEOUT_SECONDS,
    APIServiceError,
    IndexBuildCancelled,
    ModelLoadTimeout,
    RAGServices,
    RepositoryConfigurationError,
)
from rag_repo.core import indexing as indexing_module
from rag_repo.core.agent_harness import AgentHarnessError
from rag_repo.core.retrieval import IterativeDeadlineError, IterativeLimitError

MAX_REQUEST_BYTES = 64 * 1024
MAX_RESULT_BYTES = 1024 * 1024
MAX_LOGICAL_PROGRESS_BYTES = 256 * 1024
ANSWER_STARTUP_CLEANUP_SECONDS = 120.0
LOGGER = logging.getLogger(__name__)


class ClientAuthenticator:
    """Verify credentials with a bounded process-local cache and work limit."""

    def __init__(self, verifiers: set[str]) -> None:
        self._verifiers = frozenset(verifiers)
        self._cache: OrderedDict[str, None] = OrderedDict()
        self._lock = Lock()
        self._slots = BoundedSemaphore(4)

    def authorize(self, token: str) -> bool:
        if not token or len(token) > 512:
            return False
        key = client_identifier(token)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return True
        if not self._slots.acquire(blocking=False):
            raise LifecycleError(429, "authentication_busy", "Authentication is busy. Retry.")
        try:
            if not any(verify_token(token, verifier) for verifier in self._verifiers):
                return False
            with self._lock:
                self._cache[key] = None
                self._cache.move_to_end(key)
                if len(self._cache) > 128:
                    self._cache.popitem(last=False)
            return True
        finally:
            self._slots.release()


def api_error_message(error: Exception, fallback: str) -> str:
    if isinstance(
        error,
        (
            APIServiceError,
            AnswerWorkerBusyError,
            IterativeDeadlineError,
            IterativeLimitError,
            AgentHarnessError,
            indexing_module.IndexBuildInputError,
        ),
    ):
        return error.public_message
    return fallback


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    question: str = Field(min_length=1, max_length=2_000)
    repository_scope: str = Field(min_length=1, max_length=2_048)
    model: str = Field(min_length=1, max_length=512)
    method: str = Field(pattern=r"^(Semantic|Keyword|Hybrid|Iterative|Agent)$")


class ModelLoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: str = Field(min_length=1, max_length=512)


class MermaidRenderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: str = Field(min_length=1, max_length=MAX_SOURCE_BYTES)


class IndexBuildProgressResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    state: str = Field(pattern=r"^(running|cancelling)$")
    repository_label: str | None = Field(default=None, min_length=1, max_length=512)
    phase: str = Field(min_length=1, max_length=64)
    completed: int = Field(ge=0)
    total: int = Field(ge=0)
    elapsed: float = Field(ge=0)


class IndexBuildStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    index_build_active: bool
    progress: IndexBuildProgressResponse | None = None


class IndexSnapshotStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repository_generations: dict[str, str | None]


def error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"error": {"code": code, "message": message}},
    )


def _bearer_token(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            return token
    token = request.headers.get("x-api-token", "")
    return token.strip()


def _session_dependency(
    request: Request,
    sessions: SessionManager,
    authenticator: ClientAuthenticator,
    jobs: JobManager | None = None,
):
    token = _bearer_token(request)
    if not authenticator.authorize(token):
        raise LifecycleError(401, "invalid_client_token", "Invalid or missing client token.")
    session_id = request.headers.get("x-session-id")
    credential = request.headers.get("x-session-credential")
    if not session_id or not credential:
        raise LifecycleError(
            403,
            "invalid_session_credential",
            "The session credential is invalid.",
        )
    if jobs is not None:
        expired = sessions.expire()
        if expired:
            jobs.cancel_session_jobs(expired)
    return sessions.authorize(session_id, credential, token)


def create_app(
    service: RAGServices | Any | None = None,
    *,
    client_tokens: set[str] | None = None,
    sessions: SessionManager | None = None,
    jobs: JobManager | None = None,
) -> FastAPI:
    """Create the API; client_tokens is an unvalidated test-only injection."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stopped = Event()

        def expire_sessions() -> None:
            if stopped.is_set():
                return
            expired = _app.state.sessions.expire()
            if expired:
                _app.state.jobs.cancel_session_jobs(expired)
            timer = Timer(30.0, expire_sessions)
            timer.daemon = True
            timer.start()

        timer = Timer(30.0, expire_sessions)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            stopped.set()
            timer.cancel()
            _app.state.jobs.cancel_all()

    app = FastAPI(
        title="Repository Assistant Local RAG API",
        version="1.0.0",
        description="Local UI-independent repository, index, model and answer API.",
        lifespan=lifespan,
    )
    app.state.service = service
    app.state.sessions = sessions or SessionManager()
    app.state.jobs = jobs or JobManager()

    if client_tokens is not None:
        client_verifiers = {token_verifier(token) for token in client_tokens}
        app.state.credential_error = None
    else:
        try:
            client_verifiers = load_client_verifiers(
                os.environ.get("RAG_API_TOKENS_FILE"),
                os.environ.get("RAG_API_CLIENT_TOKENS"),
            )
            app.state.credential_error = (
                "API credential configuration is missing." if not client_verifiers else None
            )
        except (OSError, json.JSONDecodeError, PermissionError, ValueError) as exc:
            LOGGER.exception("API credential configuration could not be loaded.")
            client_verifiers = set()
            app.state.credential_error = str(exc)
    app.state.authenticator = ClientAuthenticator(client_verifiers)

    @app.exception_handler(LifecycleError)
    async def lifecycle_handler(_request: Request, exc: LifecycleError):
        return error_response(exc.status, exc.code, exc.message)

    @app.exception_handler(APIServiceError)
    async def service_handler(_request: Request, exc: APIServiceError):
        if isinstance(exc, RepositoryConfigurationError):
            return error_response(503, "repository_unavailable", exc.public_message)
        code = "invalid_input"
        message = exc.public_message
        if "unknown" in message.lower() or "inaccessible repository" in message.lower():
            code = "unknown_repository"
        elif "not available" in message or "not synced" in message:
            code = "repository_unavailable"
        elif "stale" in message:
            code = "stale_index"
        elif "Index unavailable" in message or "incompatible" in message:
            code = "incompatible_index"
        elif "model" in message.lower():
            code = "model_error"
        status = 404 if code == "unknown_repository" else (422 if code == "invalid_input" else 409)
        return error_response(status, code, message)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_request: Request, _exc: RequestValidationError):
        return error_response(
            422,
            "invalid_input",
            "The request body or parameters are invalid.",
        )

    @app.middleware("http")
    async def enforce_local_request_policy(request: Request, call_next):
        if request.method not in {"GET", "HEAD"}:
            content_length = request.headers.get("content-length")
            transfer_encoding = request.headers.get("transfer-encoding", "").lower()
            if transfer_encoding and "chunked" in transfer_encoding:
                return error_response(
                    413,
                    "request_too_large",
                    "Chunked JSON requests are not accepted; send a bounded Content-Length.",
                )
            try:
                length_from_header = int(content_length) if content_length else 0
            except ValueError:
                length_from_header = 0
            if length_from_header > MAX_REQUEST_BYTES:
                return error_response(
                    413,
                    "request_too_large",
                    "JSON request bodies are limited to 64 KiB.",
                )
            buffered = bytearray()
            received = 0

            try:
                while True:
                    message = await request.receive()
                    if message["type"] == "http.disconnect":
                        return error_response(
                            400,
                            "invalid_request",
                            "The request body disconnected before completion.",
                        )
                    if message["type"] != "http.request":
                        break
                    chunk = message.get("body", b"")
                    received += len(chunk)
                    if received > MAX_REQUEST_BYTES:
                        return error_response(
                            413,
                            "request_too_large",
                            "JSON request bodies are limited to 64 KiB.",
                        )
                    buffered.extend(chunk)
                    if not message.get("more_body", False):
                        break
            except Exception:
                return error_response(
                    413,
                    "request_too_large",
                    "JSON request bodies are limited to 64 KiB.",
                )

            if buffered:
                try:
                    decoded = strict_json_loads(bytes(buffered).decode("utf-8"))
                except (
                    json.JSONDecodeError,
                    UnicodeDecodeError,
                    ValueError,
                    RecursionError,
                ):
                    return error_response(
                        422,
                        "invalid_input",
                        "The JSON request body is invalid.",
                    )
                if not isinstance(decoded, dict):
                    return error_response(
                        422,
                        "invalid_input",
                        "The JSON request body must be an object.",
                    )

            replay_sent = False

            async def replay_receive():
                nonlocal replay_sent
                if replay_sent:
                    return {"type": "http.disconnect"}
                replay_sent = True
                return {
                    "type": "http.request",
                    "body": bytes(buffered),
                    "more_body": False,
                }

            request._receive = replay_receive
        allowed_hosts = {
            item.strip().lower()
            for item in os.environ.get(
                "RAG_API_ALLOWED_HOSTS",
                "api,localhost,127.0.0.1",
            ).split(",")
            if item.strip()
        }
        host = request.headers.get("host", "").strip().lower()
        host_name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        if host_name not in allowed_hosts:
            return error_response(
                403,
                "invalid_host",
                "The request Host is not allowed.",
            )
        origin = request.headers.get("origin")
        if origin is not None:
            allowed_origins = {
                item.strip()
                for item in os.environ.get(
                    "RAG_API_ALLOWED_ORIGINS",
                    "http://localhost:8501,http://127.0.0.1:8501",
                ).split(",")
                if item.strip()
            }
            if origin not in allowed_origins:
                return error_response(
                    403,
                    "invalid_origin",
                    "The request Origin is not allowed.",
                )
        return await call_next(request)

    def require_session(request: Request):
        return _session_dependency(
            request,
            app.state.sessions,
            app.state.authenticator,
            app.state.jobs,
        )

    def require_client(request: Request) -> str:
        token = _bearer_token(request)
        if not app.state.authenticator.authorize(token):
            raise LifecycleError(401, "invalid_client_token", "Invalid or missing client token.")
        return token

    def serialize_job(job) -> dict:
        state = job.state
        if job.cancellation_requested and state == "running":
            state = "cancelling"
        progress = dict(job.progress)
        response = {
            "id": job.id,
            "operation": job.operation,
            "state": state,
            "progress": progress,
        }

        def reduce_progress_details() -> bool:
            logical = progress.get("logical_progress")
            if (
                not isinstance(logical, dict)
                or logical.get("completeness") != "complete"
                or not isinstance(logical.get("activity"), list)
            ):
                return False
            reduced_activity = [
                {
                    "sequence": event["sequence"],
                    "action": event["action"],
                    "status": event["status"],
                    "request": {},
                    "result": {},
                }
                for event in logical["activity"]
            ]
            logical = {"completeness": "reduced", "activity": reduced_activity}
            progress["logical_progress"] = logical
            progress["completeness"] = "reduced"
            details = progress.get("details")
            if isinstance(details, dict):
                details = dict(details)
                activity = details.get("activity")
                if isinstance(activity, list):
                    details["activity"] = [
                        {
                            "sequence": event["sequence"],
                            "action": event["action"],
                            "status": event["status"],
                            "request": {},
                            "result": {},
                        }
                        for event in activity
                        if isinstance(event, dict)
                        and {"sequence", "action", "status"} <= event.keys()
                    ]
                progress["details"] = details
            response["progress"] = progress
            return True

        def unavailable_progress() -> dict:
            reduced = {
                "phase": progress.get("phase", "Unknown"),
                "completed": progress.get("completed", 0),
                "total": progress.get("total", 1),
            }
            if "logical_progress" in progress:
                reduced.update(
                    completeness="unavailable",
                    logical_progress={"completeness": "unavailable", "activity": []},
                    publication=progress.get("publication", "not_published"),
                )
            return reduced

        if job.error is not None:
            response["error"] = dict(job.error)
        if job.result is not None:
            encoded_result = json.dumps(job.result, ensure_ascii=False).encode("utf-8")
            if len(encoded_result) > MAX_RESULT_BYTES:
                response["error"] = {
                    "code": "result_too_large",
                    "message": "The serialized job result exceeds 1 MiB.",
                }
                response["state"] = "failure"
            else:
                response["result"] = dict(job.result)
        if job.completed_at is not None:
            response["expires_after_seconds"] = max(
                0,
                900 - int(monotonic() - job.completed_at),
            )
        if "logical_progress" in response["progress"]:
            response["progress"]["publication"] = (
                "published"
                if response["state"] == "success" and "result" in response
                else "pending"
                if response["state"] in {"queued", "running", "cancelling"}
                else "not_published"
            )
        if len(json.dumps(response, ensure_ascii=False).encode("utf-8")) > MAX_RESULT_BYTES:
            reduce_progress_details()
            if len(json.dumps(response, ensure_ascii=False).encode("utf-8")) > MAX_RESULT_BYTES:
                response["progress"] = unavailable_progress()
            if len(json.dumps(response, ensure_ascii=False).encode("utf-8")) > MAX_RESULT_BYTES:
                response.pop("result", None)
                response["state"] = "failure"
                response["error"] = {
                    "code": "result_too_large",
                    "message": "The serialized job response exceeds 1 MiB.",
                }
        if "logical_progress" in response["progress"]:
            response["progress"]["publication"] = (
                "published"
                if response["state"] == "success" and "result" in response
                else "pending"
                if response["state"] in {"queued", "running", "cancelling"}
                else "not_published"
            )
        return response

    def client_hash(token: str) -> str:
        return client_identifier(token)

    def fail_job_start(job_id: str, code: str, message: str) -> JSONResponse:
        app.state.jobs.complete(
            job_id,
            state="failure",
            error={"code": code, "message": message},
        )
        return JSONResponse(status_code=202, content=serialize_job(app.state.jobs.get(job_id)))

    def update_answer_progress(job_id: str, worker, generations=None) -> bool:
        try:
            _update_answer_progress(job_id, worker, generations)
            return True
        except Exception:
            LOGGER.exception("Answer progress processing failed.")
            try:
                worker.cancel()
            except Exception:
                LOGGER.exception("Answer worker cancellation failed.")
            app.state.jobs.complete(
                job_id,
                state="failure",
                error={
                    "code": "answer_failed",
                    "message": (
                        "Answer progress could not be published. "
                        "Cancellation was requested; backend termination is unconfirmed."
                    ),
                },
                allow_failure_after_cancellation=True,
                progress={
                    "phase": "Unavailable",
                    "completeness": "unavailable",
                    "logical_progress": {"completeness": "unavailable", "activity": []},
                    "publication": "not_published",
                },
            )
            return False

    def _update_answer_progress(job_id: str, worker, generations=None) -> None:
        snapshot = worker.snapshot()
        if snapshot is None:
            return
        details = dict(snapshot.details)
        elapsed = 0.0
        if snapshot.started:
            elapsed = max(0.0, perf_counter() - snapshot.started)
        progress = {
            "phase": snapshot.phase or "Finishing",
            "elapsed": elapsed,
            "details": details,
            "timings": dict(snapshot.timings),
        }
        if snapshot.phase == "Loading model":
            progress["phase_elapsed"] = max(0.0, perf_counter() - snapshot.phase_started)
        logical = getattr(snapshot, "logical_progress", None)
        if logical is not None:
            logical = logical.bounded(max_bytes=MAX_LOGICAL_PROGRESS_BYTES)
            logical_wire = logical.to_dict()
            progress["logical_progress"] = logical_wire
            progress["completeness"] = logical.completeness
            progress["publication"] = "pending"
            if logical.completeness != "complete":
                sequences = {event["sequence"] for event in logical_wire["activity"]}
                activity = details.get("activity")
                if isinstance(activity, list):
                    progress["details"]["activity"] = [
                        {
                            "sequence": event["sequence"],
                            "action": event["action"],
                            "status": event["status"],
                            "request": {},
                            "result": {},
                        }
                        for event in activity
                        if isinstance(event, dict) and event.get("sequence") in sequences
                    ]
        if generations is not None:
            progress["generations"] = [list(generation) for generation in generations]
        json.dumps(progress, ensure_ascii=False, allow_nan=False).encode("utf-8")
        app.state.jobs.set_progress(job_id, progress, revision=getattr(snapshot, "revision", None))

    @app.post("/v1/sessions", status_code=201)
    def create_session(request: Request):
        token = require_client(request)
        expired = app.state.sessions.expire()
        if expired:
            app.state.jobs.cancel_session_jobs(expired)
        record = app.state.sessions.create(token)
        return {
            "session_id": record.id,
            "session_credential": record.credential,
            "expires_in_seconds": 1800,
        }

    @app.get("/v1/repositories")
    def repositories(request: Request):
        require_session(request)
        if app.state.service is None:
            raise APIServiceError("API repository service is unavailable.")
        status = app.state.service.list_repositories()
        status["index_build_active"] = app.state.jobs.index_build_active()
        return status

    @app.post("/v1/mermaid-renders", responses={200: {"content": {"image/png": {}}}})
    async def mermaid_render(request: Request, payload: MermaidRenderRequest):
        require_session(request)
        try:
            source_bytes = payload.source.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise LifecycleError(422, "invalid_input", "Invalid Mermaid source encoding.") from exc
        if len(source_bytes) > MAX_SOURCE_BYTES:
            raise LifecycleError(422, "invalid_input", "Mermaid source exceeds 4096 bytes.")

        task = asyncio.create_task(render_mermaid_png(payload.source))
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=0.1)
                if not task.done() and await request.is_disconnected():
                    task.cancel()
                    raise LifecycleError(499, "request_cancelled", "Mermaid request cancelled.")
            try:
                png = await task
            except OSError as exc:
                raise LifecycleError(
                    503, "renderer_unavailable", "The Mermaid preview is unavailable."
                ) from exc
            return Response(content=png, media_type="image/png")
        finally:
            if not task.done():
                task.cancel()
            try:
                await task
            except (asyncio.CancelledError, OSError):
                pass

    @app.get("/v1/index-build-status", response_model=IndexBuildStatusResponse)
    def index_build_status(request: Request) -> dict:
        require_session(request)
        return {
            "index_build_active": app.state.jobs.index_build_active(),
            "progress": app.state.jobs.index_build_progress(),
        }

    @app.get("/v1/index-snapshot-status", response_model=IndexSnapshotStatusResponse)
    def index_snapshot_status(request: Request) -> dict:
        require_session(request)
        if app.state.service is None:
            raise APIServiceError("API repository service is unavailable.")
        return {"repository_generations": app.state.service.published_generations()}

    @app.get("/v1/health", include_in_schema=False)
    async def health():
        if app.state.credential_error:
            return JSONResponse(
                status_code=503,
                content={
                    "state": "not_ready",
                    "reason": "credential_configuration",
                    "models": "not_checked",
                    "indexes": "not_checked",
                },
            )
        return {
            "state": "ready",
            "models": "not_checked",
            "indexes": "not_checked",
        }

    @app.get("/v1/models")
    def models(request: Request):
        require_session(request)
        if app.state.service is None:
            raise APIServiceError("API model service is unavailable.")
        return app.state.service.list_models()

    @app.post("/v1/model-checks")
    def model_checks(request: Request):
        require_session(request)
        if app.state.service is None:
            raise APIServiceError("API model service is unavailable.")
        return app.state.service.list_models()

    @app.post("/v1/model-load-jobs", status_code=202)
    def model_load_jobs(
        request: Request,
        payload: ModelLoadRequest,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ):
        session = require_session(request)
        token = require_client(request)
        request_value = payload.model_dump()
        job_id, repeated = app.state.jobs.admit(
            operation="model-load",
            session_id=session.id,
            client_token=token,
            idempotency_key=idempotency_key,
            request=request_value,
        )
        if repeated:
            job = app.state.jobs.get(job_id)
            return JSONResponse(status_code=200, content=serialize_job(job))
        job = app.state.jobs.get(job_id)
        cancelled = Event()
        deadline_expired = Event()
        deadline_lock = Lock()

        def cancel_model_load() -> bool:
            cancelled.set()
            return True

        cancellation_pending = app.state.jobs.attach_cancel_callback(
            job_id,
            operation="model-load",
            cancel=cancel_model_load,
        )
        if cancellation_pending:
            cancelled.set()

        def expire_model_deadline() -> None:
            with deadline_lock:
                try:
                    current = app.state.jobs.get(job_id)
                except LifecycleError:
                    return
                if current.state != "running" or current.cancellation_requested:
                    return
                deadline_expired.set()
                app.state.jobs.set_cancel(job_id)

        deadline = Timer(MODEL_LOAD_TIMEOUT_SECONDS, expire_model_deadline)
        deadline.daemon = True
        try:
            deadline.start()
        except (OSError, RuntimeError):
            return fail_job_start(
                job_id,
                "model_error",
                "Could not start the model-load deadline.",
            )

        def run():
            try:
                if app.state.service is None:
                    raise APIServiceError("API model service is unavailable.")
                result = app.state.service.load_model(
                    payload.model,
                    cancelled=cancelled,
                )
                with deadline_lock:
                    if deadline_expired.is_set():
                        app.state.jobs.complete(
                            job_id,
                            state="failure",
                            error={
                                "code": "model_timeout",
                                "message": "Model load exceeded its 120-second deadline.",
                            },
                            allow_failure_after_cancellation=True,
                        )
                    else:
                        app.state.jobs.complete(
                            job_id,
                            state="success",
                            result=result,
                            allow_completed_success=True,
                        )
            except ModelLoadTimeout as exc:
                with deadline_lock:
                    app.state.jobs.complete(
                        job_id,
                        state="failure",
                        error={
                            "code": "model_timeout",
                            "message": exc.public_message,
                        },
                        allow_failure_after_cancellation=deadline_expired.is_set(),
                    )
            except Exception as exc:
                LOGGER.exception("Model load failed.")
                with deadline_lock:
                    timed_out = deadline_expired.is_set()
                    app.state.jobs.complete(
                        job_id,
                        state="failure",
                        error={
                            "code": "model_timeout" if timed_out else "model_error",
                            "message": (
                                "Model load exceeded its 120-second deadline."
                                if timed_out
                                else api_error_message(exc, "Model load failed.")
                            ),
                        },
                        allow_failure_after_cancellation=timed_out,
                    )
            finally:
                deadline.cancel()

        try:
            Thread(
                target=run,
                daemon=True,
                name="repository-model-load",
            ).start()
        except (OSError, RuntimeError):
            return fail_job_start(
                job_id,
                "model_error",
                "Could not start the model-load operation.",
            )
        return JSONResponse(status_code=202, content=serialize_job(job))

    @app.post("/v1/repositories/{repository_id}/index-jobs", status_code=202)
    def index_job(
        repository_id: str,
        request: Request,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ):
        session = require_session(request)
        token = require_client(request)
        request_value = {"repository_id": repository_id}
        job_id, repeated = app.state.jobs.admit(
            operation="index-build",
            session_id=session.id,
            client_token=token,
            idempotency_key=idempotency_key,
            request=request_value,
        )
        if repeated:
            job = app.state.jobs.get(job_id)
            return JSONResponse(status_code=200, content=serialize_job(job))
        job = app.state.jobs.get(job_id)
        try:
            repository_label = None
            if app.state.service is None:
                raise APIServiceError("API repository service is unavailable.")
            if hasattr(app.state.service, "repository_by_id"):
                repository = app.state.service.repository_by_id(repository_id)
                repository_label = getattr(repository, "label", None)
                if not isinstance(repository_label, str):
                    repository_label = None
        except Exception as exc:
            LOGGER.exception("Index job preflight failed.")
            code = (
                "unknown_repository"
                if "unknown" in str(exc).lower() or "inaccessible" in str(exc).lower()
                else "index_build_failed"
            )
            app.state.jobs.complete(
                job_id,
                state="failure",
                error={
                    "code": code,
                    "message": api_error_message(
                        exc,
                        (
                            "The repository is unknown or inaccessible."
                            if code == "unknown_repository"
                            else "Index build failed."
                        ),
                    ),
                },
            )
            job = app.state.jobs.get(job_id)
            return JSONResponse(status_code=202, content=serialize_job(job))
        index_started = perf_counter()
        progress: dict[str, Any] = {
            "repository_label": repository_label,
            "phase": "Starting",
            "completed": 0,
            "total": 1,
            "elapsed": 0.0,
        }
        job.progress = progress
        cancelled = Event()
        deadline_expired = Event()
        monitor_done = Event()
        app.state.jobs.set_progress(job_id, progress)

        def cancel() -> bool:
            cancelled.set()
            return True

        cancellation_pending = app.state.jobs.attach_cancel_callback(
            job_id,
            operation="index-build",
            cancel=cancel,
        )
        if cancellation_pending:
            cancelled.set()

        def expire_deadline() -> None:
            deadline_expired.set()
            app.state.jobs.set_cancel(job_id)

        deadline = Timer(60 * 60, expire_deadline)
        deadline.daemon = True
        try:
            deadline.start()
        except (OSError, RuntimeError):
            monitor_done.set()
            return fail_job_start(
                job_id,
                "index_build_failed",
                "Could not start the index-build deadline.",
            )

        def monitor_progress():
            while not monitor_done.wait(0.25):
                progress["elapsed"] = max(0.0, perf_counter() - index_started)
                app.state.jobs.set_progress(job_id, progress)

        monitor_thread = Thread(
            target=monitor_progress,
            daemon=True,
            name="repository-index-progress",
        )
        try:
            monitor_thread.start()
        except (OSError, RuntimeError):
            monitor_done.set()
            deadline.cancel()
            return fail_job_start(
                job_id,
                "index_build_failed",
                "Could not start index-build progress monitoring.",
            )

        def run():
            try:
                if app.state.service is None:
                    raise APIServiceError("API repository service is unavailable.")
                result = app.state.service.build_index_job(
                    repository_id,
                    progress,
                    cancelled,
                )
                if cancelled.is_set():
                    try:
                        repository = app.state.service.repository_by_id(repository_id)
                        _, legacy, _ = app.state.service.discover()
                        directory = indexing_module.index_directory(
                            app.state.service.index_dir,
                            repository,
                            legacy=legacy,
                        )
                        current = indexing_module.index_generation(directory)
                        published = current == result["generation"]
                    except Exception:
                        published = False
                    if deadline_expired.is_set():
                        app.state.jobs.complete(
                            job_id,
                            state="failure",
                            error={
                                "code": "index_build_timeout",
                                "message": "Index build exceeded its one-hour deadline.",
                            },
                            allow_failure_after_cancellation=True,
                        )
                    elif published:
                        app.state.jobs.complete(
                            job_id,
                            state="success",
                            result=result,
                            allow_completed_success=True,
                        )
                    else:
                        app.state.jobs.complete(
                            job_id,
                            state="cancelled",
                            error={
                                "code": "cancelled",
                                "message": "Index build was cancelled.",
                            },
                        )
                else:
                    app.state.jobs.complete(
                        job_id,
                        state="success",
                        result=result,
                        allow_completed_success=True,
                    )
            except IndexBuildCancelled:
                if deadline_expired.is_set():
                    app.state.jobs.complete(
                        job_id,
                        state="failure",
                        error={
                            "code": "index_build_timeout",
                            "message": "Index build exceeded its one-hour deadline.",
                        },
                        allow_failure_after_cancellation=True,
                    )
                else:
                    app.state.jobs.complete(
                        job_id,
                        state="cancelled",
                        error={
                            "code": "cancelled",
                            "message": "Index build was cancelled.",
                        },
                    )
            except Exception as exc:
                LOGGER.exception("Index build failed.")
                app.state.jobs.complete(
                    job_id,
                    state="failure",
                    error={
                        "code": (
                            "index_build_timeout"
                            if deadline_expired.is_set()
                            else "index_build_failed"
                        ),
                        "message": (
                            "Index build exceeded its one-hour deadline."
                            if deadline_expired.is_set()
                            else api_error_message(exc, "Index build failed.")
                        ),
                    },
                    allow_failure_after_cancellation=deadline_expired.is_set(),
                )
            finally:
                progress["elapsed"] = max(0.0, perf_counter() - index_started)
                app.state.jobs.set_progress(job_id, progress)
                monitor_done.set()
                deadline.cancel()

        try:
            Thread(target=run, daemon=True, name="repository-index-build").start()
        except (OSError, RuntimeError):
            monitor_done.set()
            deadline.cancel()
            return fail_job_start(
                job_id,
                "index_build_failed",
                "Could not start the index-build operation.",
            )
        return JSONResponse(status_code=202, content=serialize_job(job))

    @app.post("/v1/answer-jobs", status_code=202)
    def answer_job(
        request: Request,
        payload: AnswerRequest,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ):
        session = require_session(request)
        token = require_client(request)
        request_value = payload.model_dump()
        job_id, repeated = app.state.jobs.admit(
            operation="answer",
            session_id=session.id,
            client_token=token,
            idempotency_key=idempotency_key,
            request=request_value,
        )
        if repeated:
            job = app.state.jobs.get(job_id)
            return JSONResponse(status_code=200, content=serialize_job(job))
        job = app.state.jobs.get(job_id)
        prepared_ref = None
        try:
            if app.state.service is None:
                raise APIServiceError("API answer service is unavailable.")
            if (
                (payload.method != "Agent" or payload.repository_scope != "none")
                and payload.repository_scope != "all"
                and hasattr(app.state.service, "repository_by_id")
            ):
                app.state.service.repository_by_id(payload.repository_scope)
            prepared = app.state.service.prepare_answer(
                question=payload.question,
                repository_scope=payload.repository_scope,
                model=payload.model,
                method=payload.method,
            )
            prepared_ref = prepared

            def cancel() -> bool:
                return prepared_ref.worker.cancel()

            cancellation_pending = app.state.jobs.attach_answer_worker(
                job_id,
                cancel=cancel,
                heartbeat=prepared_ref.worker.heartbeat,
            )
            if cancellation_pending:
                prepared_ref.worker.cancel()
            job.progress = {
                "phase": "Repository check",
                "elapsed": 0.0,
                "generations": [list(generation) for generation in prepared_ref.generations],
            }
            if getattr(prepared_ref, "context", None) is not None:
                job.progress.update(
                    completeness="complete",
                    logical_progress={"completeness": "complete", "activity": []},
                    publication="pending",
                )
            app.state.jobs.set_progress(job_id, job.progress)
            prepared.worker.start()
        except Exception as exc:
            LOGGER.exception("Answer startup failed.")
            worker = prepared_ref.worker if prepared_ref is not None else None
            done = getattr(worker, "_done", None)
            if (
                worker is not None
                and getattr(worker, "_started", False)
                and done is not None
                and not done.is_set()
            ):
                worker.cancel()
                job_record = app.state.jobs._jobs[job_id]
                message = api_error_message(exc, "Answer startup failed.")
                job_record.state = "cancelling"
                job_record.progress = {
                    "phase": "Stopping after answer startup failed",
                    "elapsed": 0.0,
                    "startup_error": message,
                }

                def complete_partial_start_failure(timeout: float):
                    if not done.wait(timeout):
                        app.state.jobs.complete(
                            job_id,
                            state="failure",
                            error={
                                "code": "answer_cleanup_timeout",
                                "message": (
                                    "The answer worker did not stop after startup failed. "
                                    "Backend termination is unconfirmed."
                                ),
                            },
                            allow_failure_after_cancellation=True,
                        )
                        return
                    update_answer_progress(job_id, worker, prepared_ref.generations)
                    app.state.jobs.complete(
                        job_id,
                        state="failure",
                        error={
                            "code": "answer_failed",
                            "message": message,
                        },
                    )

                cleanup_thread = Thread(
                    target=complete_partial_start_failure,
                    args=(ANSWER_STARTUP_CLEANUP_SECONDS,),
                    daemon=True,
                    name="repository-answer-startup-cleanup",
                )
                try:
                    cleanup_thread.start()
                except RuntimeError:
                    complete_partial_start_failure(timeout=min(5.0, ANSWER_STARTUP_CLEANUP_SECONDS))
                return JSONResponse(status_code=202, content=serialize_job(job_record))
            code = (
                "unknown_repository"
                if "unknown" in str(exc).lower() or "inaccessible" in str(exc).lower()
                else "answer_failed"
            )
            app.state.jobs.complete(
                job_id,
                state="failure",
                error={
                    "code": code,
                    "message": api_error_message(exc, "Answer request failed."),
                },
            )
            job = app.state.jobs.get(job_id)
            return JSONResponse(status_code=202, content=serialize_job(job))

        def observe():
            if not update_answer_progress(job_id, prepared_ref.worker, prepared_ref.generations):
                return
            done, answer_result, error = prepared_ref.worker.outcome()
            if not done:
                return
            job_record = app.state.jobs._jobs[job_id]
            if prepared_ref.worker.cancelled() or job_record.cancellation_requested:
                app.state.jobs.complete(
                    job_id,
                    state="cancelled",
                    error={
                        "code": "cancelled",
                        "message": "Answer cancelled. Backend termination is unconfirmed.",
                    },
                )
                return
            if error is not None:
                LOGGER.error("Answer execution failed: %s", type(error).__name__)
                app.state.jobs.complete(
                    job_id,
                    state="failure",
                    error={
                        "code": "answer_failed",
                        "message": api_error_message(error, "Answer request failed."),
                    },
                )
                return
            try:
                if answer_result.stale:
                    app.state.jobs.complete(
                        job_id,
                        state="failure",
                        error={
                            "code": "stale_index",
                            "message": "The repository index became stale while answering.",
                        },
                    )
                    return
                if hasattr(app.state.service, "verify_pinned_answer"):
                    app.state.service.verify_pinned_answer(prepared_ref)
                result = app.state.service.serialize_answer(prepared_ref, answer_result)
                encoded = json.dumps(result, ensure_ascii=False).encode("utf-8")
                if len(encoded) > MAX_RESULT_BYTES:
                    app.state.jobs.complete(
                        job_id,
                        state="failure",
                        error={
                            "code": "result_too_large",
                            "message": "The serialized answer result exceeds 1 MiB.",
                        },
                    )
                    return
                with indexing_module.INDEX_PUBLISH_LOCK:
                    if hasattr(app.state.service, "verify_pinned_generations"):
                        app.state.service.verify_pinned_generations(prepared_ref)
                    app.state.jobs.complete(job_id, state="success", result=result)
            except Exception as exc:
                LOGGER.exception("Answer result processing failed.")
                app.state.jobs.complete(
                    job_id,
                    state="failure",
                    error={
                        "code": "answer_failed",
                        "message": api_error_message(exc, "Answer request failed."),
                    },
                )

        if hasattr(prepared_ref.worker, "add_done_callback"):
            prepared_ref.worker.add_done_callback(observe)
        else:
            Thread(
                target=lambda: (prepared_ref.worker._done.wait(), observe()),
                daemon=True,
                name="repository-answer-observer",
            ).start()
        return JSONResponse(status_code=202, content=serialize_job(job))

    @app.get("/v1/jobs/{job_id}")
    def get_job(job_id: str, request: Request):
        session = require_session(request)
        token = require_client(request)
        job = app.state.jobs.authorize_job(job_id, session.id, client_hash(token))
        app.state.sessions.touch(session.id)
        app.state.jobs.heartbeat(job_id)
        answer_record = app.state.jobs._jobs.get(job_id)
        answer_worker = (
            getattr(answer_record.heartbeat_worker, "__self__", None)
            if answer_record is not None
            else None
        )
        if answer_worker is not None:
            generations = answer_record.progress.get("generations")
            update_answer_progress(job_id, answer_worker, generations)
        job = app.state.jobs.get(job_id)
        if job.operation == "index-build":
            app.state.jobs._jobs[job_id].progress = dict(job.progress)
        return serialize_job(job)

    @app.post("/v1/jobs/{job_id}/cancel")
    def cancel_job(job_id: str, request: Request):
        session = require_session(request)
        token = require_client(request)
        app.state.sessions.touch(session.id)
        app.state.jobs.authorize_job(job_id, session.id, client_hash(token))
        job = app.state.jobs.set_cancel(job_id)
        return serialize_job(job)

    @app.get("/v1/openapi.json", include_in_schema=False)
    async def openapi_alias():
        return app.openapi()

    return app


def _environment_service() -> RAGServices:
    return RAGServices(
        repository_root=Path(os.environ.get("REPOSITORY_ROOT", "/repository")),
        index_dir=Path(os.environ.get("INDEX_DIR", "/data/index")),
        embedding_model=os.environ.get(
            "EMBEDDING_MODEL",
            "sentence-transformers/all-MiniLM-L6-v2",
        ),
        ollama_url=os.environ.get("OLLAMA_URL", "http://ollama:11434"),
        ollama_model=os.environ.get("OLLAMA_MODEL") or "mimo-v2.6:9b-q4_K_M",
        ollama_models=os.environ.get("OLLAMA_MODELS", ""),
        repository_label=os.environ.get("REPOSITORY_LABEL", ""),
        single_url=os.environ.get("REPOSITORY_URL", ""),
        urls=os.environ.get("REPOSITORY_URLS", ""),
        local_repository_root=(
            Path(os.environ["LOCAL_REPOSITORY_ROOT"])
            if os.environ.get("LOCAL_REPOSITORY_ROOT")
            else None
        ),
    )


app = create_app(_environment_service())
