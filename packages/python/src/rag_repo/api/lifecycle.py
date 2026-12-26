"""In-memory sessions, jobs, idempotency and bounded API lifecycle."""

from __future__ import annotations

import hmac
from copy import deepcopy
from dataclasses import dataclass, field
from math import isfinite
from secrets import token_bytes, token_urlsafe
from threading import Lock
from time import monotonic
from typing import Any, Callable

MAX_SESSIONS = 128
SESSION_TIMEOUT_SECONDS = 30 * 60
ANSWER_HEARTBEAT_SECONDS = 120
MAX_ANSWER_JOBS = 4
MAX_INDEX_JOBS = 1
MAX_MODEL_LOAD_JOBS = 1
MAX_RETAINED_RESULTS = 100
RESULT_RETENTION_SECONDS = 15 * 60
MAX_IDEMPOTENCY_KEYS = 1_000
IDEMPOTENCY_RETENTION_SECONDS = 24 * 60 * 60
_CLIENT_ID_KEY = token_bytes(32)


def client_identifier(token: str) -> str:
    """Derive a process-local identifier without retaining the bearer token."""
    return hmac.digest(_CLIENT_ID_KEY, token.encode("utf-8"), "sha256").hex()


class LifecycleError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass
class SessionRecord:
    id: str
    credential: str
    client_token_hash: str
    last_activity: float


@dataclass
class IdempotencyRecord:
    key: str
    client_hash: str
    session_id: str
    operation: str
    canonical_request: str
    submitted_at: float
    job_id: str


@dataclass
class JobRecord:
    id: str
    session_id: str
    operation: str
    state: str = "running"
    progress: dict[str, Any] = field(default_factory=dict)
    progress_revision: int = -1
    result: dict[str, Any] | None = None
    error: dict[str, str] | None = None
    created_at: float = field(default_factory=monotonic)
    completed_at: float | None = None
    cancellation_requested: bool = False
    cancel: Callable[[], bool] | None = None
    heartbeat_worker: Callable[[], None] | None = None
    heartbeat_deadline: float | None = None
    worker_done: Callable[[], bool] | None = None


def canonical_request(value: Any) -> str:
    """Canonicalize validated request values using sorted JSON-like keys."""
    import json

    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class SessionManager:
    def __init__(self, timeout_seconds: float = SESSION_TIMEOUT_SECONDS) -> None:
        self.timeout_seconds = timeout_seconds
        self._sessions: dict[str, SessionRecord] = {}
        self._lock = Lock()

    def create(self, client_token: str) -> SessionRecord:
        now = monotonic()
        with self._lock:
            self.expire_locked(now)
            if len(self._sessions) >= MAX_SESSIONS:
                raise LifecycleError(429, "capacity_limit", "Session capacity is full.")
            session_id = f"s_{token_urlsafe(18)}"
            credential = token_urlsafe(32)
            record = SessionRecord(
                id=session_id,
                credential=credential,
                client_token_hash=client_identifier(client_token),
                last_activity=now,
            )
            self._sessions[session_id] = record
            return record

    def authorize(self, session_id: str, credential: str, client_token: str) -> SessionRecord:
        now = monotonic()
        with self._lock:
            self.expire_locked(now)
            record = self._sessions.get(session_id)
            if record is None:
                raise LifecycleError(
                    403,
                    "invalid_session_credential",
                    "Invalid session credential.",
                )
            if (
                not record.credential
                or not credential
                or client_identifier(client_token) != record.client_token_hash
                or credential != record.credential
            ):
                raise LifecycleError(
                    403,
                    "invalid_session_credential",
                    "Invalid session credential.",
                )
            record.last_activity = now
            return record

    def touch(self, session_id: str) -> None:
        now = monotonic()
        with self._lock:
            record = self._sessions.get(session_id)
            if record is None:
                return
            record.last_activity = now

    def expire_locked(self, now: float) -> set[str]:
        expired = {
            session_id
            for session_id, record in self._sessions.items()
            if now - record.last_activity >= self.timeout_seconds
        }
        for session_id in expired:
            del self._sessions[session_id]
        return expired

    def expire(self) -> set[str]:
        with self._lock:
            return self.expire_locked(monotonic())

    def is_authorized_hash(self, session_id: str, client_hash: str) -> bool:
        with self._lock:
            record = self._sessions.get(session_id)
            return record is not None and record.client_token_hash == client_hash


class JobManager:
    def __init__(self) -> None:
        self._lock = Lock()
        self._jobs: dict[str, JobRecord] = {}
        self._keys: dict[str, IdempotencyRecord] = {}
        self._expired_jobs: dict[str, tuple[str, float]] = {}
        self._answer_count = 0
        self._index_count = 0
        self._model_load_count = 0
        self._result_reservations = 0

    @staticmethod
    def _copy_job(job: JobRecord) -> JobRecord:
        return JobRecord(
            id=job.id,
            session_id=job.session_id,
            operation=job.operation,
            state=job.state,
            progress=deepcopy(job.progress),
            progress_revision=job.progress_revision,
            result=deepcopy(job.result),
            error=deepcopy(job.error),
            created_at=job.created_at,
            completed_at=job.completed_at,
            cancellation_requested=job.cancellation_requested,
            cancel=None,
            heartbeat_worker=None,
            heartbeat_deadline=job.heartbeat_deadline,
            worker_done=None,
        )

    def expire(self) -> set[str]:
        with self._lock:
            expired_jobs, expired_keys = self.expire_locked(monotonic())
        return expired_jobs | expired_keys

    def admit(
        self,
        *,
        operation: str,
        session_id: str,
        client_token: str,
        idempotency_key: str | None,
        request: Any,
    ) -> tuple[str, bool]:
        if operation not in {"answer", "index-build", "model-load"}:
            raise LifecycleError(422, "invalid_operation", "Unsupported operation.")
        if not idempotency_key or len(idempotency_key) > 256:
            raise LifecycleError(
                422,
                "invalid_idempotency_key",
                "A bounded Idempotency-Key header is required.",
            )
        request_json = canonical_request(request)
        client_hash = client_identifier(client_token)
        key = f"{client_hash}:{session_id}:{operation}:{idempotency_key}"
        now = monotonic()
        with self._lock:
            self.expire_locked(now)
            existing = self._keys.get(key)
            if existing is not None:
                job = self._jobs.get(existing.job_id)
                if existing.canonical_request != request_json:
                    raise LifecycleError(
                        409,
                        "idempotency_conflict",
                        "The idempotency key was reused with different input.",
                    )
                if job is None:
                    raise LifecycleError(
                        410,
                        "result_expired",
                        "The original job result has expired.",
                    )
                return job.id, True
            if len(self._keys) >= MAX_IDEMPOTENCY_KEYS:
                raise LifecycleError(
                    429,
                    "key_capacity_limit",
                    "Idempotency key capacity is full.",
                )
            if self._result_reservations >= MAX_RETAINED_RESULTS:
                raise LifecycleError(
                    429,
                    "capacity_limit",
                    "Retained job result capacity is full.",
                )
            if operation == "answer" and self._answer_count >= MAX_ANSWER_JOBS:
                raise LifecycleError(429, "busy", "At most four answer jobs may run concurrently.")
            if operation == "index-build" and self._index_count >= MAX_INDEX_JOBS:
                raise LifecycleError(429, "busy", "An index build is already running.")
            if operation == "model-load" and self._model_load_count >= MAX_MODEL_LOAD_JOBS:
                raise LifecycleError(429, "busy", "A model-load operation is already running.")

            job_id = f"j_{token_urlsafe(24)}"
            job = JobRecord(
                id=job_id,
                session_id=session_id,
                operation=operation,
                heartbeat_deadline=(
                    now + ANSWER_HEARTBEAT_SECONDS if operation == "answer" else None
                ),
            )
            self._jobs[job_id] = job
            self._result_reservations += 1
            if operation == "answer":
                self._answer_count += 1
            elif operation == "index-build":
                self._index_count += 1
            else:
                self._model_load_count += 1
            self._keys[key] = IdempotencyRecord(
                key=key,
                client_hash=client_hash,
                session_id=session_id,
                operation=operation,
                canonical_request=request_json,
                submitted_at=now,
                job_id=job_id,
            )
            return job_id, False

    def expire_locked(self, now: float) -> tuple[set[str], set[str]]:
        expired_jobs: set[str] = set()
        expired_keys: set[str] = set()
        for job_id, job in list(self._jobs.items()):
            if job.completed_at is not None and now - job.completed_at >= RESULT_RETENTION_SECONDS:
                del self._jobs[job_id]
                self._expired_jobs[job_id] = (job.session_id, now)
                self._result_reservations = max(0, self._result_reservations - 1)
                expired_jobs.add(job_id)
        for job_id, (_session_id, expired_at) in list(self._expired_jobs.items()):
            if now - expired_at >= IDEMPOTENCY_RETENTION_SECONDS:
                del self._expired_jobs[job_id]
        if len(self._expired_jobs) > MAX_IDEMPOTENCY_KEYS:
            oldest = sorted(
                self._expired_jobs.items(),
                key=lambda item: item[1][1],
            )
            for job_id, _ in oldest[: len(oldest) - MAX_IDEMPOTENCY_KEYS]:
                del self._expired_jobs[job_id]
        for key, record in list(self._keys.items()):
            job = self._jobs.get(record.job_id)
            active = job is not None and job.state == "running"
            if not active and now - record.submitted_at >= IDEMPOTENCY_RETENTION_SECONDS:
                del self._keys[key]
                expired_keys.add(key)
        return expired_jobs, expired_keys

    def heartbeat(self, job_id: str) -> JobRecord:
        now = monotonic()
        worker_heartbeat: Callable[[], None] | None = None
        cancel: Callable[[], bool] | None = None
        with self._lock:
            self.expire_locked(now)
            job = self._jobs.get(job_id)
            if job is None:
                raise LifecycleError(410, "result_expired", "The job result has expired.")
            worker_heartbeat = job.heartbeat_worker
            if job.operation == "answer" and job.state == "running":
                if job.heartbeat_deadline is not None and now >= job.heartbeat_deadline:
                    cancel = job.cancel
                else:
                    job.heartbeat_deadline = now + ANSWER_HEARTBEAT_SECONDS
            else:
                cancel = None
        if worker_heartbeat is not None:
            worker_heartbeat()
        if cancel is not None:
            try:
                accepted = cancel()
            except Exception:
                accepted = False
            if accepted:
                with self._lock:
                    recorded = self._jobs.get(job_id)
                    if recorded is not None:
                        recorded.cancellation_requested = True
        return job

    def set_progress(
        self, job_id: str, progress: dict[str, Any], *, revision: int | None = None
    ) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if (
                job is not None
                and (job.operation != "answer" or job.completed_at is None)
                and (revision is None or revision > job.progress_revision)
            ):
                job.progress = deepcopy(progress)
                if revision is not None:
                    job.progress_revision = revision

    def attach_answer_worker(
        self,
        job_id: str,
        *,
        cancel: Callable[[], bool],
        heartbeat: Callable[[], None],
    ) -> bool:
        """Atomically register worker callbacks and return any pending cancellation."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.operation != "answer":
                raise LifecycleError(404, "unknown_job", "The answer job is no longer available.")
            job.cancel = cancel
            job.heartbeat_worker = heartbeat
            return job.cancellation_requested

    def attach_cancel_callback(
        self,
        job_id: str,
        *,
        operation: str,
        cancel: Callable[[], bool],
    ) -> bool:
        """Atomically register a job cancellation callback and report pending cancellation."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.operation != operation:
                raise LifecycleError(404, "unknown_job", "The job is no longer available.")
            job.cancel = cancel
            return job.cancellation_requested

    def index_build_active(self) -> bool:
        with self._lock:
            return self._index_count > 0

    def index_build_progress(self) -> dict[str, Any] | None:
        with self._lock:
            for job in self._jobs.values():
                if job.operation != "index-build" or job.state not in {"running", "cancelling"}:
                    continue
                progress = deepcopy(job.progress)
                completed = progress.get("completed")
                total = progress.get("total")
                elapsed = progress.get("elapsed")
                return {
                    "state": job.state,
                    "repository_label": progress.get("repository_label")
                    if isinstance(progress.get("repository_label"), str)
                    and progress.get("repository_label")
                    else None,
                    "phase": progress.get("phase")
                    if isinstance(progress.get("phase"), str) and progress.get("phase")
                    else "Starting",
                    "completed": completed if type(completed) is int and completed >= 0 else 0,
                    "total": total if type(total) is int and total >= 0 else 1,
                    "elapsed": (
                        float(elapsed)
                        if type(elapsed) in {int, float} and isfinite(elapsed) and elapsed >= 0
                        else 0.0
                    ),
                }
        return None

    def get(self, job_id: str) -> JobRecord:
        with self._lock:
            self.expire_locked(monotonic())
            job = self._jobs.get(job_id)
            if job is None:
                if job_id in self._expired_jobs:
                    raise LifecycleError(410, "result_expired", "The job result has expired.")
                raise LifecycleError(410, "result_expired", "The job result has expired.")
            return self._copy_job(job)

    def authorize_job(self, job_id: str, session_id: str, client_hash: str) -> JobRecord:
        with self._lock:
            self.expire_locked(monotonic())
            job = self._jobs.get(job_id)
            if job is None:
                expired = self._expired_jobs.get(job_id)
                if expired is not None and expired[0] == session_id:
                    raise LifecycleError(410, "result_expired", "The job result has expired.")
                raise LifecycleError(404, "unknown_job", "The job was not found.")
            if job.session_id != session_id:
                raise LifecycleError(404, "unknown_job", "The job was not found.")
        return job

    def set_cancel(self, job_id: str) -> JobRecord:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise LifecycleError(410, "result_expired", "The job result has expired.")
            if job.state != "running":
                return self._copy_job(job)
            cancel = job.cancel
            if cancel is None:
                job.cancellation_requested = True
                return self._copy_job(job)
            try:
                accepted = cancel()
            except Exception:
                accepted = False
            if accepted:
                job.cancellation_requested = True
            return self._copy_job(job)

    def cancel_session_jobs(self, session_ids: set[str]) -> None:
        callbacks: list[tuple[JobRecord, Callable[[], bool]]] = []
        with self._lock:
            for job in self._jobs.values():
                if job.session_id in session_ids and job.state == "running":
                    cancel = job.cancel
                    if cancel is not None:
                        callbacks.append((job, cancel))
                    else:
                        job.cancellation_requested = True
        for job, cancel in callbacks:
            try:
                if cancel():
                    with self._lock:
                        recorded = self._jobs.get(job.id)
                        if recorded is not None:
                            recorded.cancellation_requested = True
            except Exception:
                continue

    def cancel_all(self) -> None:
        callbacks: list[tuple[JobRecord, Callable[[], bool]]] = []
        with self._lock:
            for job in self._jobs.values():
                if job.state == "running":
                    cancel = job.cancel
                    if cancel is not None:
                        callbacks.append((job, cancel))
                    else:
                        job.cancellation_requested = True
        for job, cancel in callbacks:
            try:
                if cancel():
                    with self._lock:
                        recorded = self._jobs.get(job.id)
                        if recorded is not None:
                            recorded.cancellation_requested = True
            except Exception:
                continue

    def complete(
        self,
        job_id: str,
        *,
        state: str,
        result: dict[str, Any] | None = None,
        error: dict[str, str] | None = None,
        allow_completed_success: bool = False,
        allow_failure_after_cancellation: bool = False,
        progress: dict[str, Any] | None = None,
    ) -> None:
        now = monotonic()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or (job.operation == "answer" and job.completed_at is not None):
                return
            if (
                job.cancellation_requested
                and state in {"success", "failure"}
                and not (state == "success" and allow_completed_success)
                and not (state == "failure" and allow_failure_after_cancellation)
            ):
                state = "cancelled"
                result = None
                error = {
                    "code": "cancelled",
                    "message": "Operation cancelled. Backend termination is unconfirmed.",
                }
            job.state = state
            job.completed_at = now
            job.result = deepcopy(result)
            job.error = deepcopy(error)
            if progress is not None:
                job.progress = deepcopy(progress)
            if job.operation == "answer":
                self._answer_count = max(0, self._answer_count - 1)
            elif job.operation == "index-build":
                self._index_count = max(0, self._index_count - 1)
            else:
                self._model_load_count = max(0, self._model_load_count - 1)
