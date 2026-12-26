"""UI-independent repository, index, model and answer services."""

from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from dataclasses import dataclass
from http.client import HTTPException
from json import JSONDecodeError
from pathlib import Path, PurePosixPath, PureWindowsPath
from threading import Event, Lock, Thread, Timer
from time import monotonic, perf_counter
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, build_opener

import requests

from rag_repo.api.answer_worker import AnswerResult, AnswerWorker
from rag_repo.api.answer_worker import answer as run_answer
from rag_repo.api.auth import strict_json_loads
from rag_repo.core.answer_contract import AnswerContext, AnswerScope, RepositorySnapshot
from rag_repo.core.cpu_tuning import SynchronizedEmbeddings, cpu_tuning_session
from rag_repo.core.indexing import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    INDEX_BUILD_LOCK,
    MAX_SCOPE_INDEX_BYTES,
    build_index,
    create_embeddings,
    index_directory,
    index_generation,
    index_storage_size,
)
from rag_repo.core.retrieval import MAX_QUESTION_CHARS
from rag_repo.core.scanner import SCAN_POLICY_VERSION, index_is_current, scan_repository
from rag_repo.core.services import load_repository_snapshot, repository_scope

LOGGER = logging.getLogger(__name__)


class APIServiceError(ValueError):
    """Safe actionable UI-independent service failure."""

    def __init__(self, message: str) -> None:
        self.public_message = message
        super().__init__(message)


class RepositoryConfigurationError(APIServiceError):
    """Repository configuration could not be loaded."""


class IndexBuildCancelled(RuntimeError):
    """Raised when an API index build is cooperatively cancelled."""


class ModelLoadTimeout(APIServiceError):
    """Raised when an Ollama model-load request exceeds its total deadline."""


MODEL_LOAD_TIMEOUT_SECONDS = 120.0


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OLLAMA_URL_OPENER = build_opener(_NoRedirectHandler())


def urlopen(url: str, timeout: float):
    return _OLLAMA_URL_OPENER.open(url, timeout=timeout)


def _environment_flag(name: str, default: str = "0") -> bool:
    value = os.environ.get(name, default)
    if value not in {"0", "1"}:
        raise APIServiceError(f"{name} must be 0 or 1.")
    return value == "1"


def normalize_model_name(model: str) -> str:
    return model.removesuffix(":latest")


def _safe_skipped_file_details(entries) -> tuple[int, list[str], bool]:
    if not isinstance(entries, list):
        return 0, [], False
    safe_entries = []
    omitted = False
    for entry in entries:
        if not isinstance(entry, str):
            omitted = True
            continue
        path, separator, raw_reason = entry.partition(": ")
        relative = PurePosixPath(path)
        windows = PureWindowsPath(path)
        if (
            not separator
            or any(unicodedata.category(character).startswith("C") for character in path)
            or relative.is_absolute()
            or windows.is_absolute()
            or windows.root
            or windows.drive
            or ".." in relative.parts
            or ".." in windows.parts
            or re.match(r"^[A-Za-z]:", path)
        ):
            omitted = True
            continue
        if raw_reason in {
            "suspected secret",
            "binary content",
            "missing or not a regular file",
            "file changed while reading",
            "symbolic link, junction, or reparse point",
        } or re.fullmatch(r"exceeds \d+ bytes", raw_reason):
            reason = raw_reason
        elif "utf-8" in raw_reason.casefold() or "decode" in raw_reason.casefold():
            reason = "invalid text encoding"
            omitted = True
        else:
            reason = "could not be read"
            omitted = True
        if len(path) > 400:
            omitted = True
            continue
        safe_entries.append(f"{path}: {reason}")
    return len(entries), safe_entries[:100], omitted or len(safe_entries) > 100


@dataclass
class PreparedAnswer:
    worker: AnswerWorker
    loaded: list[tuple[object, object, list, dict]]
    generations: list[tuple[str, str]]
    scope_label: str
    question: str
    method: str
    model: str
    all_repositories: bool = False
    legacy: bool = False
    context: AnswerContext | None = None


class EmbeddingSlot:
    def __init__(self) -> None:
        self._lock = Lock()
        self._value = None

    def get(self, factory, model: str):
        with self._lock:
            if self._value is None:
                self._value = SynchronizedEmbeddings(factory(model))
            return self._value


class RAGServices:
    """Own repository discovery, snapshots, embeddings, models and answer execution."""

    def __init__(
        self,
        *,
        repository_root: Path,
        index_dir: Path,
        embedding_model: str,
        ollama_url: str,
        ollama_model: str,
        ollama_models: str = "",
        repository_label: str = "",
        single_url: str = "",
        urls: str = "",
        local_repository_root: Path | None = None,
        embedding_factory=None,
    ) -> None:
        self.repository_root = repository_root
        self.index_dir = index_dir
        self.embedding_model = embedding_model
        self.ollama_url = ollama_url.rstrip("/")
        self.ollama_model = ollama_model
        self.ollama_models = ollama_models
        self.repository_label = repository_label
        self.single_url = single_url
        self.urls = urls
        self.local_repository_root = local_repository_root
        self.embedding_factory = embedding_factory or create_embeddings
        self.embedding_slot = EmbeddingSlot()

    def embeddings(self):
        return self.embedding_slot.get(self.embedding_factory, self.embedding_model)

    def discover(self):
        try:
            repositories, legacy, labels = repository_scope(
                self.repository_root,
                single_url=self.single_url,
                urls=self.urls,
                local_root=self.local_repository_root,
                configured_label=self.repository_label,
            )
        except (OSError, ValueError) as exc:
            LOGGER.exception("Repository discovery failed.")
            raise RepositoryConfigurationError("Repository configuration unavailable.") from exc
        return repositories, legacy, labels

    def published_generations(self) -> dict[str, str | None]:
        """Return lightweight current-pointer state without loading metadata or indexes."""
        repositories, legacy, _ = self.discover()
        generations: dict[str, str | None] = {}
        for repository in repositories:
            if not repository.available:
                generations[repository.identity] = None
                continue
            directory = index_directory(self.index_dir, repository, legacy=legacy)
            try:
                generations[repository.identity] = index_generation(directory)
            except (OSError, RuntimeError, ValueError):
                generations[repository.identity] = None
        return generations

    def list_repositories(self) -> dict:
        repositories, legacy, labels = self.discover()
        response_repositories = []
        for repository in repositories:
            label = labels.get(repository.identity, repository.label)
            directory = index_directory(self.index_dir, repository, legacy=legacy)
            pointer = directory / "current"
            published_generation = None
            state = {"state": "missing", "current": False, "generation": None}
            if not repository.available:
                state = {"state": "unavailable", "current": False, "generation": None}
            elif pointer.is_file():
                try:
                    generation = index_generation(directory)
                    published_generation = generation
                    metadata_path = directory / generation / "metadata.json"
                    if index_storage_size(directory, generation) > MAX_SCOPE_INDEX_BYTES:
                        raise ValueError("Index exceeds the storage size limit.")
                    metadata = strict_json_loads(metadata_path.read_text(encoding="utf-8"))
                    if not isinstance(metadata, dict):
                        raise ValueError("Invalid index metadata.")
                    compatible = (
                        type(metadata.get("version")) is int
                        and metadata["version"] == 1
                        and metadata.get("scan_policy_version") == SCAN_POLICY_VERSION
                        and metadata.get("model") == self.embedding_model
                        and (metadata.get("chunk_size"), metadata.get("chunk_overlap"))
                        == (CHUNK_SIZE, CHUNK_OVERLAP)
                        and metadata.get("repository") == str(repository.path.resolve())
                        and (
                            getattr(repository, "url", None) is None
                            or metadata.get("repository_identity") == repository.identity
                        )
                    )
                    if not compatible:
                        state = {"state": "incompatible", "current": False, "generation": None}
                    else:
                        current = index_is_current(repository.path, metadata)
                        skipped_count, safe_skipped, skipped_truncated = _safe_skipped_file_details(
                            metadata.get("skipped", [])
                        )
                        state = {
                            "state": "ready" if current else "stale",
                            "current": current,
                            "generation": generation,
                            "skipped_file_count": skipped_count,
                            "skipped_files": safe_skipped[:100],
                            "skipped_files_truncated": (
                                len(safe_skipped) > 100 or skipped_truncated
                            ),
                            "created_at": metadata.get("created_at"),
                            "refresh_summary": metadata.get("refresh_summary"),
                        }
                except (OSError, KeyError, TypeError, JSONDecodeError, ValueError, RuntimeError):
                    state = {"state": "incompatible", "current": False, "generation": None}
            response_repositories.append(
                {
                    "id": repository.identity,
                    "label": label,
                    "available": repository.available,
                    "published_generation": published_generation,
                    "index": state,
                }
            )
        return {
            "repositories": response_repositories,
            "all": len(response_repositories) > 1,
        }

    def repository_by_id(self, repository_id: str):
        repositories, _, _ = self.discover()
        for repository in repositories:
            if repository.identity == repository_id:
                return repository
        raise APIServiceError("Unknown or inaccessible repository.")

    def configured_model_names(self) -> list[str]:
        names: list[str] = []
        seen: set[str] = set()
        for model in (self.ollama_model, *self.ollama_models.split(",")):
            name = model.strip()
            normalized = normalize_model_name(name)
            if name and normalized not in seen:
                names.append(name)
                seen.add(normalized)
        return names

    def list_models(self) -> dict:
        try:
            with urlopen(f"{self.ollama_url}/api/tags", timeout=5) as response:
                body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise APIServiceError("Installed-model response exceeds 1 MiB.")
            data = strict_json_loads(body.decode("utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("models"), list):
                raise APIServiceError("Invalid model list.")
            installed_names: list[str] = []
            installed_seen: set[str] = set()
            if len(data["models"]) > 512:
                raise APIServiceError("Installed-model response contains too many models.")
            for entry in data["models"]:
                if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
                    raise APIServiceError("Invalid model list.")
                name = entry["name"].strip()
                if not name:
                    raise APIServiceError("Invalid model list.")
                if len(name) > 512:
                    raise APIServiceError("An installed model name exceeds 512 characters.")
                if name not in installed_seen:
                    installed_names.append(name)
                    installed_seen.add(name)
            error = None
        except (OSError, URLError, HTTPException, ValueError, KeyError, JSONDecodeError) as exc:
            installed_names = []
            error = str(exc)

        allocations: dict[str, dict] = {}
        for model in self.configured_model_names():
            allocation, allocation_error = self.model_allocation(model)
            allocations[model] = {
                "allocation": allocation,
                "error": allocation_error,
            }
        return {
            "configured": self.configured_model_names(),
            "installed": installed_names,
            "error": error,
            "allocations": allocations,
        }

    def model_allocation(self, model: str) -> tuple[str, str | None]:
        try:
            with urlopen(f"{self.ollama_url}/api/ps", timeout=5) as response:
                body = response.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise APIServiceError("Running-model response exceeds 1 MiB.")
            data = strict_json_loads(body.decode("utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("models"), list):
                raise APIServiceError("Invalid running-model list.")
            for entry in data["models"]:
                if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
                    raise APIServiceError("Invalid running-model list.")
                if normalize_model_name(entry["name"]) != normalize_model_name(model):
                    continue
                size, vram = entry.get("size"), entry.get("size_vram")
                if type(size) is not int or size <= 0 or type(vram) is not int or vram < 0:
                    raise APIServiceError("Invalid model allocation.")
                if vram == 0:
                    return "CPU", None
                if vram >= size:
                    return "GPU", None
                return "Mixed CPU/GPU", None
            return "Not loaded", None
        except (
            OSError,
            URLError,
            HTTPException,
            JSONDecodeError,
            APIServiceError,
            KeyError,
            ValueError,
            RecursionError,
        ) as exc:
            return "Unknown", str(exc)

    def validate_model(self, model: str) -> None:
        normalized = normalize_model_name(model)
        if normalized not in {
            normalize_model_name(configured) for configured in self.configured_model_names()
        }:
            raise APIServiceError("The model is not configured.")
        status = self.list_models()
        if status["error"]:
            raise APIServiceError("Could not retrieve installed models.")
        if normalized not in {normalize_model_name(installed) for installed in status["installed"]}:
            raise APIServiceError("The selected answer model is not installed.")

    def load_model(self, model: str, cancelled: Event | None = None) -> dict:
        if cancelled is not None and cancelled.is_set():
            raise APIServiceError("Model load cancelled.")
        self.validate_model_for_load(model)
        if cancelled is not None and cancelled.is_set():
            raise APIServiceError("Model load cancelled.")
        deadline_at = monotonic() + MODEL_LOAD_TIMEOUT_SECONDS
        deadline_expired = Event()
        monitor_done = Event()
        response_holder = [None]
        deadline = Timer(MODEL_LOAD_TIMEOUT_SECONDS, deadline_expired.set)
        deadline.daemon = True
        try:
            deadline.start()
        except (OSError, RuntimeError) as exc:
            raise APIServiceError("Could not start the model-load timeout monitor.") from exc

        try:
            try:
                response = requests.post(
                    f"{self.ollama_url}/api/generate",
                    json={"model": model, "stream": False},
                    timeout=(5, MODEL_LOAD_TIMEOUT_SECONDS),
                    stream=True,
                    headers={"Accept-Encoding": "identity"},
                    allow_redirects=False,
                )
            except requests.Timeout as exc:
                if deadline_expired.is_set() or monotonic() >= deadline_at:
                    raise ModelLoadTimeout(
                        "Ollama model load exceeded its 120-second deadline."
                    ) from exc
                raise APIServiceError("Ollama model-load request timed out.") from exc
            except requests.RequestException as exc:
                raise APIServiceError("Ollama model-load request failed.") from exc
            response_holder[0] = response

            def monitor_request() -> None:
                while not monitor_done.wait(0.05):
                    if deadline_expired.is_set() or (cancelled is not None and cancelled.is_set()):
                        try:
                            response_holder[0].close()
                        except Exception:
                            pass
                        return

            monitor = Thread(
                target=monitor_request,
                daemon=True,
                name="ollama-model-load-monitor",
            )
            try:
                monitor.start()
            except (OSError, RuntimeError) as exc:
                response.close()
                raise APIServiceError("Could not start the model-load monitor.") from exc

            status_code = getattr(response, "status_code", None)
            if isinstance(status_code, int) and 300 <= status_code < 400:
                raise APIServiceError("Ollama model-load request redirected unexpectedly.")
            response.raise_for_status()
            headers = getattr(response, "headers", {})
            encoding = headers.get("content-encoding", "identity").lower()
            if encoding not in {"", "identity"}:
                raise APIServiceError("Compressed Ollama model-load responses are not accepted.")
            try:
                content = response.raw.read(1024 * 1024 + 1)
            except Exception as exc:
                if deadline_expired.is_set() or monotonic() >= deadline_at:
                    raise ModelLoadTimeout(
                        "Ollama model load exceeded its 120-second deadline."
                    ) from exc
                if cancelled is not None and cancelled.is_set():
                    raise APIServiceError("Model load cancelled.") from exc
                raise APIServiceError("Ollama model-load response failed.") from exc
            if deadline_expired.is_set() or monotonic() >= deadline_at:
                raise ModelLoadTimeout("Ollama model load exceeded its 120-second deadline.")
            if cancelled is not None and cancelled.is_set():
                raise APIServiceError("Model load cancelled.")
            if len(content) > 1024 * 1024:
                raise APIServiceError("Ollama model-load response exceeds 1 MiB.")
            try:
                data = strict_json_loads(content.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
                raise APIServiceError("Invalid Ollama model-load response.") from exc
            if deadline_expired.is_set() or monotonic() >= deadline_at:
                raise ModelLoadTimeout("Ollama model load exceeded its 120-second deadline.")
            if cancelled is not None and cancelled.is_set():
                raise APIServiceError("Model load cancelled.")
        finally:
            monitor_done.set()
            deadline.cancel()
            if response_holder[0] is not None:
                response_holder[0].close()
        if isinstance(data, dict) and "error" in data:
            LOGGER.error("Ollama returned a model-load error.")
            raise APIServiceError("Ollama model load failed.")
        if (
            not isinstance(data, dict)
            or data.get("done") is not True
            or data.get("done_reason") != "load"
        ):
            raise APIServiceError("Invalid Ollama model-load response.")
        return {"model": model, "state": "load_request_completed"}

    def validate_model_for_load(self, model: str) -> None:
        normalized = normalize_model_name(model)
        if normalized not in {
            normalize_model_name(configured) for configured in self.configured_model_names()
        }:
            raise APIServiceError("The model is not configured.")
        status = self.list_models()
        if status["error"]:
            raise APIServiceError("Could not retrieve installed models.")
        if normalized not in {normalize_model_name(installed) for installed in status["installed"]}:
            raise APIServiceError("The selected model is not installed.")

    def prepare_answer_model(
        self, model: str, worker: AnswerWorker, progress: AnswerResult
    ) -> None:
        worker.check()
        allocation, error = self.model_allocation(model)
        worker.check()
        if error is not None:
            LOGGER.error("Could not check answer-model allocation.")
            raise APIServiceError("Could not check whether the answer model is loaded.")
        if allocation != "Not loaded":
            return
        progress.phase = "Loading model"
        progress.details["stage"] = "Loading model"
        progress.phase_started = perf_counter()
        worker.publish(progress)
        try:
            self.load_model(model, cancelled=worker._cancelled)
            worker.check()
        finally:
            progress.timings["Loading model"] = perf_counter() - progress.phase_started

    def build_index_job(
        self,
        repository_id: str,
        progress: dict,
        cancelled: Event,
    ) -> dict:
        def check() -> None:
            if cancelled.is_set():
                raise IndexBuildCancelled("Index build cancelled.")

        repository = self.repository_by_id(repository_id)
        if not repository.available:
            raise APIServiceError("Repository is not synced or available.")
        _, legacy, _ = self.discover()
        directory = index_directory(self.index_dir, repository, legacy=legacy)
        reuse_embeddings = _environment_flag("EMBEDDING_REUSE", "1")
        tune_cpu = _environment_flag("EMBEDDING_CPU_TUNE", "0")
        progress.update({"phase": "Scanning", "completed": 0, "total": 1, "elapsed": 0.0})
        started = perf_counter()
        check()
        scan = scan_repository(repository.path)
        skipped_count, skipped_details, skipped_truncated = _safe_skipped_file_details(scan.skipped)
        progress.update(
            {
                "phase": "Scanning",
                "completed": len(scan.files),
                "total": len(scan.files),
                "skipped": skipped_details,
                "skipped_count": skipped_count,
                "skipped_truncated": skipped_truncated,
                "elapsed": perf_counter() - started,
            }
        )
        check()
        progress.update(
            {
                "phase": "Loading embeddings",
                "completed": 0,
                "total": 1,
                "elapsed": perf_counter() - started,
            }
        )
        embedding_model = self.embeddings()
        check()

        def report(stage: str, completed: int, total: int) -> None:
            check()
            progress.update(
                {
                    "phase": (
                        "Embedding"
                        if stage == "embedding"
                        else "Tuning CPU"
                        if stage == "tuning"
                        else "Saving"
                        if stage == "saving"
                        else "Preparing"
                    ),
                    "completed": completed,
                    "total": total,
                    "elapsed": perf_counter() - started,
                }
            )

        with INDEX_BUILD_LOCK:
            with cpu_tuning_session(
                embedding_model.backend,
                self.index_dir,
                enabled=tune_cpu,
            ) as tune_embeddings:
                metadata = build_index(
                    scan,
                    repository.path,
                    directory,
                    self.embedding_model,
                    embedding_model,
                    on_progress=report,
                    tune_embeddings=tune_embeddings,
                    reuse_embeddings=reuse_embeddings,
                    repository_identity=repository.identity,
                    check=check,
                )
        progress.update(
            {
                "phase": "Complete",
                "completed": 1,
                "total": 1,
                "elapsed": perf_counter() - started,
                "skipped": skipped_details,
                "skipped_count": skipped_count,
                "skipped_truncated": skipped_truncated,
            }
        )
        return {
            "repository_id": repository.identity,
            "generation": index_generation(directory),
            "metadata": {
                "created_at": metadata.get("created_at"),
                "skipped": skipped_details,
                "skipped_file_count": skipped_count,
                "skipped_files_truncated": skipped_truncated,
                "refresh_summary": metadata.get("refresh_summary"),
            },
            "progress": dict(progress),
        }

    def prepare_answer(
        self,
        *,
        question: str,
        repository_scope: str,
        model: str,
        method: str,
    ) -> PreparedAnswer:
        self.validate_model(model)
        if not question.strip():
            raise APIServiceError("Enter a question.")
        if len(question) > MAX_QUESTION_CHARS:
            raise APIServiceError(f"Question exceeds the {MAX_QUESTION_CHARS:,}-character limit.")
        if method not in {"Semantic", "Keyword", "Hybrid", "Iterative", "Agent"}:
            raise APIServiceError("Invalid search method.")
        if normalize_model_name(model) not in {
            normalize_model_name(configured) for configured in self.configured_model_names()
        }:
            raise APIServiceError("The model is not configured.")

        if method == "Agent" and repository_scope == "none":
            context = AnswerContext(
                question=question,
                mode="Agent",
                model=model,
                scope=AnswerScope(kind="none"),
                snapshots=(),
            )
            worker = AnswerWorker(
                lambda worker: run_answer(
                    worker,
                    question=question,
                    method=method,
                    model=model,
                    context=context,
                    base_url=self.ollama_url,
                    loaded=[],
                    all_repositories=False,
                    get_embeddings=lambda: self.embeddings(),
                    prepare_model=lambda worker, progress: self.prepare_answer_model(
                        model, worker, progress
                    ),
                ),
                lease_timeout_seconds=120,
            )
            return PreparedAnswer(
                worker=worker,
                loaded=[],
                generations=[],
                scope_label="Agent (no repository)",
                question=question,
                method=method,
                model=model,
                context=context,
            )

        repositories, legacy, labels = self.discover()
        if repository_scope == "all":
            if len(repositories) <= 1:
                raise APIServiceError("All repositories requires multiple configured repositories.")
            scope = repositories
            scope_label = "All repositories"
            all_repositories = True
        else:
            repository = next(
                (item for item in repositories if item.identity == repository_scope),
                None,
            )
            if repository is None:
                raise APIServiceError("Unknown or inaccessible repository.")
            scope = (repository,)
            scope_label = labels.get(repository.identity, repository.label)
            all_repositories = False

        loaded: list[tuple[object, object, list, dict]] = []
        generations: list[tuple[str, str]] = []
        loaded_bytes = 0
        for repository in scope:
            if not repository.available:
                raise APIServiceError(f"{repository.label}: Repository is not available.")
            directory = index_directory(self.index_dir, repository, legacy=legacy)
            if not (directory / "current").is_file():
                raise APIServiceError(f"{repository.label}: Index not built.")
            try:
                generation = index_generation(directory)
                snapshot = load_repository_snapshot(
                    repository,
                    self.index_dir,
                    self.embedding_model,
                    legacy=legacy,
                    generation=generation,
                    remaining_scope_bytes=MAX_SCOPE_INDEX_BYTES - loaded_bytes,
                )
                if not index_is_current(repository.path, snapshot.metadata):
                    raise APIServiceError(f"{repository.label}: The repository index is stale.")
            except APIServiceError:
                raise
            except (OSError, RuntimeError, ValueError) as exc:
                if "exceeds the index size limit" in str(exc).lower():
                    raise APIServiceError(str(exc)) from exc
                raise APIServiceError(
                    f"{repository.label}: Index unavailable or incompatible."
                ) from exc
            loaded_bytes += snapshot.size_bytes
            loaded.append((snapshot.repository, snapshot.index, snapshot.chunks, snapshot.metadata))
            generations.append((repository.identity, generation))

        context = None
        if method == "Agent":
            context = AnswerContext(
                question=question,
                mode=method,
                model=model,
                scope=AnswerScope(
                    kind="all" if all_repositories else "repository",
                    repository_id=None if all_repositories else scope[0].identity,
                ),
                snapshots=tuple(
                    RepositorySnapshot(
                        repository_id=repository.identity,
                        label=labels.get(repository.identity, repository.label),
                        generation=generation,
                    )
                    for repository, (_, generation) in zip(scope, generations)
                ),
            )

        worker = AnswerWorker(
            lambda worker: run_answer(
                worker,
                question=question,
                method=method,
                model=model,
                context=context,
                base_url=self.ollama_url,
                loaded=loaded,
                all_repositories=all_repositories,
                get_embeddings=lambda: self.embeddings(),
                prepare_model=lambda worker, progress: self.prepare_answer_model(
                    model, worker, progress
                ),
            ),
            lease_timeout_seconds=120,
        )
        return PreparedAnswer(
            worker=worker,
            loaded=loaded,
            generations=generations,
            scope_label=scope_label,
            question=question,
            method=method,
            model=model,
            all_repositories=all_repositories,
            legacy=legacy,
            context=context,
        )

    def verify_pinned_answer(self, prepared: PreparedAnswer) -> None:
        """Reject a completed answer if a pinned generation or source scope changed."""
        if prepared.context is not None and prepared.context.scope.kind == "none":
            return
        repositories, _, _ = self.discover()
        pinned = {repository_id: generation for repository_id, generation in prepared.generations}
        if prepared.all_repositories and {
            repository.identity for repository in repositories
        } != set(pinned):
            raise APIServiceError("The repository scope changed.")
        final_repositories, legacy, _ = self.discover()
        if prepared.all_repositories and {
            repository.identity for repository in final_repositories
        } != set(pinned):
            raise APIServiceError("The repository scope changed.")
        found: set[str] = set()
        for repository in final_repositories:
            if repository.identity not in pinned:
                continue
            found.add(repository.identity)
            if not repository.available:
                raise APIServiceError(f"{repository.label}: Repository is not available.")
            generation = pinned[repository.identity]
            directory = index_directory(self.index_dir, repository, legacy=legacy)
            try:
                if not (directory / "current").is_file():
                    raise APIServiceError(f"{repository.label}: Index not built.")
                if index_generation(directory) != generation:
                    raise APIServiceError(f"{repository.label}: The repository index changed.")
                metadata_path = directory / generation / "metadata.json"
                metadata = strict_json_loads(metadata_path.read_text(encoding="utf-8"))
                if not index_is_current(repository.path, metadata):
                    raise APIServiceError(f"{repository.label}: The repository index is stale.")
            except APIServiceError:
                raise
            except (OSError, JSONDecodeError, KeyError, RuntimeError, TypeError, ValueError) as exc:
                raise APIServiceError(
                    f"{repository.label}: Index unavailable or incompatible."
                ) from exc

        if found != set(pinned):
            raise APIServiceError("The repository scope changed.")
        if prepared.all_repositories:
            latest_repositories, _, _ = self.discover()
            if {repository.identity for repository in latest_repositories} != set(pinned):
                raise APIServiceError("The repository scope changed.")

    def verify_pinned_generations(self, prepared: PreparedAnswer) -> None:
        """Check pinned generation pointers during the short publication lock."""
        pinned = dict(prepared.generations)
        loaded_repositories = {
            repository.identity: repository
            for repository, _index, _chunks, _metadata in prepared.loaded
        }
        if set(loaded_repositories) != set(pinned):
            raise APIServiceError("The repository scope changed.")
        for repository_id, generation in pinned.items():
            repository = loaded_repositories[repository_id]
            directory = index_directory(self.index_dir, repository, legacy=prepared.legacy)
            try:
                if index_generation(directory) != generation:
                    raise APIServiceError(f"{repository.label}: The repository index changed.")
            except APIServiceError:
                raise
            except (OSError, RuntimeError, ValueError) as exc:
                raise APIServiceError(
                    f"{repository.label}: Index unavailable or incompatible."
                ) from exc

    def serialize_answer(
        self,
        prepared: PreparedAnswer,
        answer_result,
    ) -> dict:
        sources = []
        repository_ids = {
            repository.label: repository.identity for repository, _, _, _ in prepared.loaded
        }
        for source in answer_result.sources:
            chunk = source.chunk
            repository_id = source.identity
            if repository_id is None:
                repository_id = repository_ids.get(source.repository)
            sources.append(
                {
                    "repository_id": repository_id,
                    "repository": source.repository,
                    "path": chunk.path,
                    "start_line": chunk.start_line,
                    "end_line": chunk.end_line,
                    "excerpt": chunk.text,
                }
            )
        serialized = {
            "attribution": {
                "question": prepared.question,
                "model": prepared.model,
                "method": prepared.method,
                "repository_scope": prepared.scope_label,
            },
            "answer": answer_result.answer,
            "sources": sources,
            "details": dict(answer_result.details),
            "evidence_numbers": list(answer_result.evidence_numbers),
            "incomplete_source_numbers": list(answer_result.incomplete_source_numbers),
            "warnings": (
                ["The repository index became stale while answering."]
                if answer_result.stale
                else []
            ),
            "timings": dict(answer_result.timings),
        }
        if prepared.context is not None:
            logical_result = answer_result.logical_result
            if logical_result is None or logical_result.context != prepared.context:
                raise APIServiceError("The logical answer result does not match the submitted job.")
            serialized["logical_result"] = logical_result.to_dict()
        return serialized
