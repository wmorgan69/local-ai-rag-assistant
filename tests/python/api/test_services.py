import json
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace

import pytest
from rag_repo.api.services import APIServiceError, ModelLoadTimeout, PreparedAnswer, RAGServices
from rag_repo.core.agent_harness import AgentResult
from rag_repo.core.indexing import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    build_index,
    index_directory,
    load_index,
)
from rag_repo.core.scanner import SCAN_POLICY_VERSION, ScanResult, SourceFile


@pytest.fixture
def answer_model_service(tmp_path, monkeypatch):
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=tmp_path / "index",
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model", lambda _model: None)
    monkeypatch.setattr(service, "model_allocation", lambda _model: ("Not loaded", None))
    return service


def test_answer_loads_cold_model_before_answering_original_question(
    answer_model_service, monkeypatch
):
    service = answer_model_service
    started, release = Event(), Event()
    calls = []

    def load(model, cancelled=None):
        calls.append(("load", model))
        started.set()
        assert release.wait(5)
        return {"model": model, "state": "load_request_completed"}

    def respond(**kwargs):
        calls.append(("answer", kwargs["question"]))
        return AgentResult("Original answer.", [], [], "answered")

    monkeypatch.setattr(service, "load_model", load)
    monkeypatch.setattr("rag_repo.api.answer_worker.run_agent_harness", respond)
    prepared = service.prepare_answer(
        question="Original question", repository_scope="none", model="model", method="Agent"
    )
    prepared.worker.start()
    try:
        assert started.wait(2)
        assert prepared.worker.snapshot().phase == "Loading model"
        assert calls == [("load", "model")]
        release.set()
        assert prepared.worker._done.wait(5)
        done, result, error = prepared.worker.outcome()
        assert done and error is None
        assert result.answer == "Original answer."
        assert "Loading model" in result.timings
        assert calls == [("load", "model"), ("answer", "Original question")]
    finally:
        release.set()
        prepared.worker._done.wait(5)


def test_answer_skips_preload_for_a_running_model(answer_model_service, monkeypatch):
    service = answer_model_service
    monkeypatch.setattr(service, "model_allocation", lambda _model: ("GPU", None))
    monkeypatch.setattr(
        service, "load_model", lambda *_args, **_kwargs: pytest.fail("Already loaded")
    )
    monkeypatch.setattr(
        "rag_repo.api.answer_worker.run_agent_harness",
        lambda **_kwargs: AgentResult("Warm answer.", [], [], "answered"),
    )
    prepared = service.prepare_answer(
        question="Question", repository_scope="none", model="model", method="Agent"
    )
    prepared.worker.start()
    assert prepared.worker._done.wait(5)
    _, result, error = prepared.worker.outcome()
    assert error is None
    assert result.answer == "Warm answer."
    assert "Loading model" not in result.timings


def test_stop_during_answer_model_load_does_not_generate(answer_model_service, monkeypatch):
    service = answer_model_service
    started = Event()

    def load(_model, cancelled=None):
        started.set()
        assert cancelled.wait(5)
        raise APIServiceError("Model load cancelled.")

    monkeypatch.setattr(service, "load_model", load)
    monkeypatch.setattr(
        "rag_repo.api.answer_worker.run_agent_harness",
        lambda **_kwargs: pytest.fail("Cancelled load must not generate"),
    )
    prepared = service.prepare_answer(
        question="Question", repository_scope="none", model="model", method="Agent"
    )
    prepared.worker.start()
    try:
        assert started.wait(2)
        assert prepared.worker.cancel()
        assert prepared.worker._done.wait(5)
        assert prepared.worker.outcome() == (True, None, None)
    finally:
        prepared.worker.cancel()
        prepared.worker._done.wait(5)


@pytest.mark.parametrize("allocation_error", [None, "Ollama unavailable"])
def test_answer_model_preparation_failure_does_not_generate(
    answer_model_service, monkeypatch, allocation_error
):
    service = answer_model_service
    if allocation_error:
        monkeypatch.setattr(
            service, "model_allocation", lambda _model: ("Unknown", allocation_error)
        )

    def fail_load(*_args, **_kwargs):
        raise ModelLoadTimeout("Ollama model load exceeded its 120-second deadline.")

    monkeypatch.setattr(service, "load_model", fail_load)
    monkeypatch.setattr(
        "rag_repo.api.answer_worker.run_agent_harness",
        lambda **_kwargs: pytest.fail("Failed model preparation must not generate"),
    )
    prepared = service.prepare_answer(
        question="Question", repository_scope="none", model="model", method="Agent"
    )
    prepared.worker.start()
    assert prepared.worker._done.wait(5)
    done, result, error = prepared.worker.outcome()
    assert done and result is None
    assert isinstance(error, APIServiceError)
    assert ("Could not check" if allocation_error else "120-second deadline") in str(error)


def test_environment_service_defaults_to_quantized_answer_model(tmp_path, monkeypatch):
    monkeypatch.setenv("REPOSITORY_ROOT", str(tmp_path))
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "indexes"))
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)

    from rag_repo.api.server import _environment_service

    service = _environment_service()

    assert service.ollama_model == "mimo-v2.6:9b-q4_K_M"


def test_published_generations_reads_only_current_pointers(tmp_path, monkeypatch):
    repository = SimpleNamespace(
        identity="repository-one",
        label="Repository One",
        available=True,
        path=tmp_path,
    )
    unavailable = SimpleNamespace(
        identity="repository-two",
        label="Repository Two",
        available=False,
        path=tmp_path / "unavailable",
    )
    index_root = tmp_path / "indexes"
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=index_root,
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "discover", lambda: ([repository, unavailable], True, {}))
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory",
        lambda _root, repo, **_kwargs: index_root / repo.identity,
    )
    monkeypatch.setattr(
        "rag_repo.api.services.index_generation",
        lambda _directory: "generation-one",
    )
    monkeypatch.setattr("rag_repo.api.services.index_storage_size", lambda *_args: 100)
    monkeypatch.setattr("rag_repo.api.services.index_storage_size", lambda *_args: 100)
    monkeypatch.setattr("rag_repo.api.services.index_storage_size", lambda *_args: 100)

    assert service.published_generations() == {
        "repository-one": "generation-one",
        "repository-two": None,
    }


def test_discover_includes_local_checkout_with_managed_repository(tmp_path, monkeypatch):
    local = tmp_path / "local"
    managed = tmp_path / "managed"
    local.mkdir()
    (local / ".git").mkdir()
    managed.mkdir()
    monkeypatch.setenv("REPOSITORY_ROOT", str(managed))
    monkeypatch.setenv("LOCAL_REPOSITORY_ROOT", str(local))
    monkeypatch.setenv("REPOSITORY_URL", "https://github.com/example/project.git")
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "indexes"))
    from rag_repo.api.server import _environment_service

    service = _environment_service()

    repositories, legacy, labels = service.discover()

    assert [repository.label for repository in repositories] == [
        "Local - local",
        "Managed - example/project",
    ]
    assert not legacy
    assert labels[repositories[0].identity] == "Local - local"
    assert labels[repositories[1].identity] == "Managed - example/project"


def test_hybrid_indexes_are_separate_and_legacy_single_url_path_is_preserved(
    repository, tmp_path, fake_embeddings
):
    url = "https://github.com/example/project.git"
    managed_root = tmp_path / "managed"
    managed_root.mkdir()
    subprocess.run(["git", "init", "-q", str(managed_root)], check=True)
    subprocess.run(
        ["git", "-C", str(managed_root), "remote", "add", "origin", url],
        check=True,
    )
    service = RAGServices(
        repository_root=managed_root,
        local_repository_root=repository,
        index_dir=tmp_path / "indexes",
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
        single_url=url,
    )
    repositories, legacy, _ = service.discover()
    assert len(repositories) == 2
    assert not legacy

    scan = ScanResult(
        files=[SourceFile("README.md", "Synthetic repository evidence.")],
        skipped=[],
        revision=None,
        fingerprint="a" * 64,
    )
    destinations = []
    for item in repositories:
        identity = item.identity if item.url is not None else None
        destination = index_directory(tmp_path / "indexes", item, legacy=legacy)
        destinations.append(destination)
        build_index(
            scan,
            item.path,
            destination,
            "embedding",
            fake_embeddings,
            repository_identity=identity,
        )
        _, chunks, metadata = load_index(
            destination,
            item.path,
            "embedding",
            repository_identity=identity,
        )
        assert chunks
        assert metadata["repository_identity"] == identity
    assert len(set(destinations)) == 2

    legacy_service = RAGServices(
        repository_root=managed_root,
        index_dir=tmp_path / "indexes",
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
        single_url=url,
    )
    (legacy_repository,), legacy, _ = legacy_service.discover()
    assert legacy
    assert index_directory(tmp_path / "indexes", legacy_repository, legacy=legacy) == (
        tmp_path / "indexes"
    )


def test_verify_pinned_answer_rejects_changed_generation(tmp_path: Path, monkeypatch):
    repository = SimpleNamespace(
        identity="repository-one",
        label="Repository One",
        available=True,
        path=tmp_path,
    )
    index_dir = tmp_path / "indexes"
    directory = index_dir / "repository-one"
    (directory / "generation-two").mkdir(parents=True)
    (directory / "current").write_text("generation-two", encoding="ascii")
    (directory / "generation-two" / "metadata.json").write_text(
        json.dumps({"generation": "generation-two"}),
        encoding="ascii",
    )
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=index_dir,
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "discover", lambda: ([repository], True, {}))
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory",
        lambda *_args, **_kwargs: directory,
    )
    monkeypatch.setattr(
        "rag_repo.api.services.index_generation",
        lambda _directory: "generation-two",
    )
    prepared = PreparedAnswer(
        worker=object(),
        loaded=[],
        generations=[("repository-one", "generation-one")],
        scope_label="Repository One",
        question="Question?",
        method="Semantic",
        model="model",
    )

    with pytest.raises(ValueError, match="repository index changed"):
        service.verify_pinned_answer(prepared)


def test_final_generation_check_rejects_replaced_pointer(tmp_path: Path, monkeypatch):
    repository = SimpleNamespace(
        identity="repository-one",
        label="Repository One",
        path=tmp_path,
    )
    index_root = tmp_path / "indexes"
    directory = index_root / "repository-one"
    directory.mkdir(parents=True)
    (directory / "current").write_text("generation-two", encoding="ascii")
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=index_root,
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory",
        lambda *_args, **_kwargs: directory,
    )
    monkeypatch.setattr(
        "rag_repo.api.services.index_generation",
        lambda _directory: "generation-two",
    )
    prepared = PreparedAnswer(
        worker=object(),
        loaded=[(repository, object(), [], {})],
        generations=[("repository-one", "generation-one")],
        scope_label="Repository One",
        question="Question?",
        method="Semantic",
        model="model",
    )

    with pytest.raises(ValueError, match="repository index changed"):
        service.verify_pinned_generations(prepared)


def test_verify_pinned_all_scope_rejects_added_repository(tmp_path, monkeypatch):
    repository = SimpleNamespace(
        identity="repository-one",
        label="repository-one",
        available=True,
        path=tmp_path,
    )
    added = SimpleNamespace(
        identity="repository-two",
        label="repository-two",
        available=True,
        path=tmp_path / "added",
    )
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=tmp_path / "indexes",
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "discover", lambda: ([repository, added], False, {}))
    prepared = PreparedAnswer(
        worker=object(),
        loaded=[],
        generations=[("repository-one", "generation-one")],
        scope_label="All repositories",
        question="Question?",
        method="Semantic",
        model="model",
        all_repositories=True,
    )

    with pytest.raises(ValueError, match="repository scope changed"):
        service.verify_pinned_answer(prepared)


def test_verify_pinned_all_scope_rechecks_after_index_validation(tmp_path, monkeypatch):
    repository = SimpleNamespace(
        identity="repository-one",
        label="repository-one",
        available=True,
        path=tmp_path / "repository",
    )
    added = SimpleNamespace(
        identity="repository-two",
        label="repository-two",
        available=True,
        path=tmp_path / "added",
    )
    index_root = tmp_path / "indexes"
    generation_dir = index_root / "repository-one" / "generation-one"
    generation_dir.mkdir(parents=True)
    (generation_dir.parent / "current").write_text("generation-one", encoding="ascii")
    (generation_dir / "metadata.json").write_text(
        json.dumps({"created_at": "synthetic-time"}),
        encoding="utf-8",
    )
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=index_root,
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    discoveries = []

    def discover():
        discoveries.append(True)
        repositories = [repository] if len(discoveries) <= 2 else [repository, added]
        return repositories, True, {}

    monkeypatch.setattr(service, "discover", discover)
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory",
        lambda *_args, **_kwargs: index_root / "repository-one",
    )
    monkeypatch.setattr(
        "rag_repo.api.services.index_generation",
        lambda _directory: "generation-one",
    )
    monkeypatch.setattr("rag_repo.api.services.index_storage_size", lambda *_args: 100)
    monkeypatch.setattr("rag_repo.api.services.index_is_current", lambda *_args: True)
    prepared = PreparedAnswer(
        worker=object(),
        loaded=[],
        generations=[("repository-one", "generation-one")],
        scope_label="All repositories",
        question="Question?",
        method="Semantic",
        model="model",
        all_repositories=True,
    )

    with pytest.raises(ValueError, match="repository scope changed"):
        service.verify_pinned_answer(prepared)
    assert len(discoveries) == 3


def test_repository_status_returns_only_bounded_relative_skip_details(tmp_path, monkeypatch):
    repository = SimpleNamespace(
        identity="repository-one",
        label="repository-one",
        available=True,
        path=tmp_path / "repository",
    )
    index_root = tmp_path / "indexes"
    generation_dir = index_root / "repository-one" / "generation-one"
    generation_dir.mkdir(parents=True)
    skipped = [
        "relative.md: binary content",
        "../outside.md: unsafe path",
        "/absolute/path.md: unsafe path",
        r"C:\private\file.md: unsafe path",
        r"\rooted.md: unsafe path",
        r"folder\..\secret.md: unsafe path",
        "readme\u202e.md: suspicious filename",
        *[f"file-{number}.md: skipped" for number in range(110)],
    ]
    (generation_dir / "metadata.json").write_text(
        json.dumps(
            {
                "version": 1,
                "repository": str(repository.path.resolve()),
                "model": "embedding",
                "scan_policy_version": SCAN_POLICY_VERSION,
                "chunk_size": CHUNK_SIZE,
                "chunk_overlap": CHUNK_OVERLAP,
                "fingerprint": "a" * 64,
                "file_state": None,
                "skipped": skipped,
            }
        ),
        encoding="utf-8",
    )
    (generation_dir / "index.faiss").write_bytes(b"synthetic")
    (generation_dir.parent / "current").write_text("generation-one", encoding="ascii")
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=index_root,
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "discover", lambda: ([repository], True, {}))
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory",
        lambda *_args, **_kwargs: index_root / "repository-one",
    )
    monkeypatch.setattr(
        "rag_repo.api.services.index_generation",
        lambda _directory: "generation-one",
    )
    monkeypatch.setattr("rag_repo.api.services.index_storage_size", lambda *_args: 100)
    monkeypatch.setattr("rag_repo.api.services.index_is_current", lambda *_args: True)

    status = service.list_repositories()["repositories"][0]["index"]

    assert status["skipped_file_count"] == len(skipped)
    assert len(status["skipped_files"]) == 100
    assert status["skipped_files"][0] == "relative.md: binary content"
    assert status["skipped_files_truncated"]
    assert all(
        name not in item
        for item in status["skipped_files"]
        for name in ("outside.md", "absolute", "rooted.md", "secret.md", "\u202e")
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [("model", "different-embedding"), ("scan_policy_version", 0)],
)
def test_repository_status_rejects_incompatible_model_or_scan_policy(
    tmp_path, monkeypatch, field, value
):
    repository = SimpleNamespace(
        identity="repository-one",
        label="repository-one",
        available=True,
        path=tmp_path / "repository",
        url=None,
    )
    index_root = tmp_path / "indexes"
    generation_dir = index_root / "repository-one" / "generation-one"
    generation_dir.mkdir(parents=True)
    metadata = {
        "version": 1,
        "repository": str(repository.path.resolve()),
        "model": "embedding",
        "scan_policy_version": 15,
        "chunk_size": 1000,
        "chunk_overlap": 200,
        "fingerprint": "a" * 64,
        "file_state": None,
    }
    metadata[field] = value
    (generation_dir.parent / "current").write_text("generation-one", encoding="ascii")
    (generation_dir / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
    (generation_dir / "index.faiss").write_bytes(b"synthetic")
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=index_root,
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "discover", lambda: ([repository], True, {}))
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory",
        lambda *_args, **_kwargs: index_root / "repository-one",
    )
    monkeypatch.setattr(
        "rag_repo.api.services.index_generation", lambda _directory: "generation-one"
    )
    monkeypatch.setattr("rag_repo.api.services.index_is_current", lambda *_args: True)

    status = service.list_repositories()["repositories"][0]["index"]

    assert status["state"] == "incompatible"


@pytest.mark.parametrize("metadata_text", ["null", "[]"])
def test_repository_status_treats_nonobject_metadata_as_incompatible(
    tmp_path, monkeypatch, metadata_text
):
    repository = SimpleNamespace(
        identity="repository-one",
        label="repository-one",
        available=True,
        path=tmp_path / "repository",
        url=None,
    )
    index_root = tmp_path / "indexes"
    generation_dir = index_root / "repository-one" / "generation-one"
    generation_dir.mkdir(parents=True)
    (generation_dir.parent / "current").write_text("generation-one", encoding="ascii")
    (generation_dir / "metadata.json").write_text(metadata_text, encoding="utf-8")
    (generation_dir / "index.faiss").write_bytes(b"synthetic")
    service = RAGServices(
        repository_root=tmp_path,
        index_dir=index_root,
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "discover", lambda: ([repository], True, {}))
    monkeypatch.setattr(
        "rag_repo.api.services.index_directory",
        lambda *_args, **_kwargs: index_root / "repository-one",
    )
    monkeypatch.setattr(
        "rag_repo.api.services.index_generation", lambda _directory: "generation-one"
    )

    status = service.list_repositories()["repositories"][0]["index"]

    assert status["state"] == "incompatible"


def test_model_load_cancellation_closes_response(monkeypatch):
    class Raw:
        closed = False

        def read(self, _size):
            return b'{"done":true}'

    class FakeResponse:
        def __init__(self):
            self.raw = Raw()
            self.closed = False

        def raise_for_status(self):
            return None

        def close(self):
            self.closed = True
            self.raw.closed = True

    response = FakeResponse()
    cancelled = Event()

    def post(*args, **kwargs):
        cancelled.set()
        return response

    monkeypatch.setattr(
        "rag_repo.api.services.requests.post",
        post,
    )
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("."),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model_for_load", lambda _model: None)
    with pytest.raises(ValueError, match="cancelled"):
        service.load_model("model", cancelled=cancelled)


def test_model_load_total_deadline_closes_trickling_response(monkeypatch):
    class Raw:
        closed = False

        def __init__(self, response_closed):
            self.response_closed = response_closed

        def read(self, _size):
            if self.response_closed.wait(1):
                raise OSError("response closed by deadline")
            return b'{"done":true,"done_reason":"load"}'

    class Response:
        headers = {}

        def __init__(self):
            self.response_closed = Event()
            self.raw = Raw(self.response_closed)
            self.closed = False

        def raise_for_status(self):
            return None

        def close(self):
            self.closed = True
            self.raw.closed = True
            self.response_closed.set()

    response = Response()
    monkeypatch.setattr("rag_repo.api.services.MODEL_LOAD_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr("rag_repo.api.services.requests.post", lambda *args, **kwargs: response)
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("."),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model_for_load", lambda _model: None)

    with pytest.raises(ModelLoadTimeout, match="120-second deadline"):
        service.load_model("model")
    assert response.closed


def test_validate_model_rejects_unconfigured_or_uninstalled(monkeypatch):
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("."),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="configured",
        ollama_models="",
    )
    monkeypatch.setattr(
        service,
        "list_models",
        lambda: {"configured": ["configured"], "installed": ["configured"], "error": None},
    )
    service.validate_model("configured")
    with pytest.raises(ValueError, match="not configured"):
        service.validate_model("other")
    monkeypatch.setattr(
        service,
        "list_models",
        lambda: {"configured": ["configured"], "installed": [], "error": None},
    )
    with pytest.raises(ValueError, match="not installed"):
        service.validate_model("configured")


def test_model_endpoints_do_not_follow_redirects():
    class RedirectHandler(BaseHTTPRequestHandler):
        requests = []

        def do_GET(self):
            self.requests.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/redirect-target")
            self.end_headers()

        def log_message(self, _format, *_args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        service = RAGServices(
            repository_root=Path("."),
            index_dir=Path("."),
            embedding_model="embedding",
            ollama_url=f"http://127.0.0.1:{server.server_port}",
            ollama_model="configured",
        )

        status = service.list_models()

        assert status["error"] is not None
        assert status["allocations"]["configured"]["allocation"] == "Unknown"
        assert RedirectHandler.requests == ["/api/tags", "/api/ps"]
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def test_model_load_rejects_redirect_without_following(monkeypatch):
    class Response:
        is_redirect = True
        headers = {}
        status_code = 302

        def raise_for_status(self):
            return

        def close(self):
            return

    request_options = {}

    def post(*_args, **kwargs):
        request_options.update(kwargs)
        return Response()

    monkeypatch.setattr("rag_repo.api.services.requests.post", post)
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("."),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model_for_load", lambda _model: None)

    with pytest.raises(ValueError, match="redirected unexpectedly"):
        service.load_model("model")

    assert request_options["allow_redirects"] is False


def test_pre_cancelled_model_load_never_calls_ollama(monkeypatch):
    called = []
    monkeypatch.setattr(
        "rag_repo.api.services.requests.post",
        lambda *args, **kwargs: called.append(True),
    )
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("."),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    cancelled = Event()
    cancelled.set()
    with pytest.raises(ValueError, match="cancelled"):
        service.load_model("model", cancelled=cancelled)
    assert called == []


@pytest.mark.parametrize("content", [b"\xff", b"{bad-json"])
def test_model_load_rejects_malformed_json(monkeypatch, content):
    class Raw:
        closed = False

        def read(self, _size):
            return content

    class Response:
        def __init__(self):
            self.raw = Raw()

        def raise_for_status(self):
            return None

        def close(self):
            self.raw.closed = True

    monkeypatch.setattr(
        "rag_repo.api.services.requests.post",
        lambda *args, **kwargs: Response(),
    )
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("."),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model_for_load", lambda _model: None)
    with pytest.raises(ValueError, match="Invalid Ollama model-load response"):
        service.load_model("model")


def test_model_load_does_not_expose_upstream_error(monkeypatch):
    class Raw:
        closed = False

        def read(self, _size):
            return b'{"error":"sensitive internal path"}'

    class Response:
        def __init__(self):
            self.raw = Raw()

        def raise_for_status(self):
            return None

        def close(self):
            self.raw.closed = True

    monkeypatch.setattr("rag_repo.api.services.requests.post", lambda *args, **kwargs: Response())
    service = RAGServices(
        repository_root=Path("."),
        index_dir=Path("."),
        embedding_model="embedding",
        ollama_url="http://ollama",
        ollama_model="model",
    )
    monkeypatch.setattr(service, "validate_model_for_load", lambda _model: None)
    with pytest.raises(ValueError) as error:
        service.load_model("model")
    assert str(error.value) == "Ollama model load failed."
