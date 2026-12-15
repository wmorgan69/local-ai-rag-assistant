import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from html.parser import HTMLParser
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
from threading import Event, Lock
from types import SimpleNamespace
from urllib.error import URLError

import httpx
import pytest
import requests
import streamlit as st
from streamlit.testing.v1 import AppTest

from repo_core.indexing import build_index, index_directory
from repo_core.repository import discover_repositories
from repo_core.retrieval import NO_CITATION_WARNING
from repo_core.scanner import index_is_current, scan_repository

APP_PATH = Path(__file__).resolve().parents[2] / "src" / "repo_rag" / "app.py"
MODEL = "sentence-transformers/all-MiniLM-L6-v2"


def evaluated_response(prompt, answer):
    options = json.loads(prompt.split("Evidence options (JSON):\n", 1)[1].split("\n\n", 1)[0])
    return json.dumps(
        {
            "claims": [
                {
                    "text": answer,
                    "references": [{"option": 1, "quote": options[0]["text"][:100]}],
                }
            ],
        }
    )


@pytest.fixture(autouse=True)
def answer_test_harness(monkeypatch):
    """Keep legacy model stubs while exercising the worker and streaming transport."""
    import repo_core.indexing as indexing
    import repo_core.retrieval as retrieval
    import repo_core.scanner as scanner
    import repo_rag.answer_worker as worker
    from repo_rag.ollama_transport import generate

    def forward(module, name):
        def call(*args, **kwargs):
            return getattr(module, name)(*args, **kwargs)

        return call

    for module, names in (
        (
            indexing,
            (
                "search",
                "search_all",
                "keyword_search",
                "keyword_search_all",
                "hybrid_search",
                "hybrid_search_all",
                "semantic_rerank",
            ),
        ),
        (
            retrieval,
            (
                "answer_question",
                "evaluate_evidence",
                "iterative_search",
                "prefer_source_mix",
            ),
        ),
        (scanner, ("index_is_current",)),
    ):
        for name in names:
            monkeypatch.setattr(worker, name, forward(module, name))

    class MetadataStream(httpx.AsyncByteStream):
        def __init__(self, metadata):
            self.metadata = metadata

        async def __aiter__(self):
            yield json.dumps(self.metadata).encode()

    def stubbed_generate(prompt, model, base_url, cancellation, timeout_seconds, **mode):
        def respond(request):
            payload = json.loads(request.content)
            if request.url.path == "/api/show":
                if model in ("qwen3:8b", "mimo-v2.6:9b"):
                    return httpx.Response(
                        200,
                        stream=MetadataStream(
                            {
                                "capabilities": ["completion", "thinking"],
                                "thinking": {"values": [False, True]},
                            }
                        ),
                    )
                return httpx.Response(200, stream=MetadataStream({"capabilities": ["completion"]}))
            options = payload["options"]
            kwargs = {
                "model": payload["model"],
                "base_url": base_url,
                "temperature": options["temperature"],
                "timeout": timeout_seconds,
                "format": payload.get("format"),
                "num_predict": options["num_predict"],
            }
            if "think" in payload:
                kwargs["reasoning"] = payload["think"]
            fake = sys.modules["langchain_ollama"].ChatOllama(**kwargs)
            response = fake.invoke(payload["messages"][0]["content"])
            frame = {
                "message": {"content": response.content},
                "done": True,
                "done_reason": getattr(response, "response_metadata", {}).get("done_reason"),
            }
            return httpx.Response(200, json=frame)

        return generate(
            prompt,
            model,
            base_url,
            cancellation,
            timeout_seconds,
            transport=httpx.MockTransport(respond),
            **mode,
        )

    monkeypatch.setattr(worker, "generate", stubbed_generate)
    original_run = AppTest._run

    def run_and_wait(app, *args, **kwargs):
        result = original_run(app, *args, **kwargs)
        if not getattr(app, "_manual_answer", False) and "answer_job" in app.session_state:
            job = app.session_state["answer_job"]
            assert job["worker"]._done.wait(10), "answer worker did not finish"
            result = original_run(app)
        return result

    monkeypatch.setattr(AppTest, "_run", run_and_wait)
    return original_run


@pytest.fixture(autouse=True)
def clear_resource_cache():
    st.cache_resource.clear()
    st.cache_data.clear()
    yield
    st.cache_resource.clear()
    st.cache_data.clear()


def configure_app(monkeypatch, repository, tmp_path):
    monkeypatch.delenv("REPOSITORY_URL", raising=False)
    monkeypatch.delenv("REPOSITORY_URLS", raising=False)
    monkeypatch.setenv("REPOSITORY_ROOT", str(repository))
    monkeypatch.setenv("REPOSITORY_LABEL", r"C:\repos\light-controller-simulator")
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "index"))
    monkeypatch.setenv("EMBEDDING_MODEL", MODEL)
    monkeypatch.setenv("OLLAMA_MODEL", "phi4")
    monkeypatch.setenv(
        "OLLAMA_MODELS",
        "other:latest,qwen2.5-coder:latest,qwen2.5-coder:7b,qwen3:8b,ministral-3:8b",
    )
    monkeypatch.setenv("EMBEDDING_REUSE", "1")
    monkeypatch.setenv("EMBEDDING_CPU_TUNE", "0")


def model_ready(*args, **kwargs):
    return BytesIO(b'{"models": [{"name": "phi4:latest"}]}')


def button(app, label):
    return next(item for item in app.button if item.label == label)


def selectbox(app, label):
    return next(item for item in app.selectbox if item.label == label)


def fake_iterative_search(_question, candidates, *_args, **kwargs):
    kwargs["intent_progress"]("Find evidence", ["direct evidence"], [])
    return candidates[:1]


def model_list(*names):
    return BytesIO(json.dumps({"models": [{"name": name} for name in names]}).encode())


def test_app_starts_with_moved_entrypoint(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def unavailable(*args, **kwargs):
        raise URLError("model unavailable")

    monkeypatch.setattr("urllib.request.urlopen", unavailable)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert app.title[0].value == "Ask your repository"
    assert any("Iterative evaluates multiple sources" in item.value for item in app.caption)
    assert any("Could not retrieve installed models" in item.value for item in app.warning)
    assert any("model unavailable" in item.value for item in app.text)
    assert any(
        "stMainBlockContainer" in item.value and "max-width: none" in item.value
        for item in app.markdown
    )
    assert app.selectbox[0].value == "light-controller-simulator"
    assert app.selectbox[0].disabled
    assert (tmp_path / "index" / "current").is_file()
    assert any("Index ready" in item.value for item in app.markdown)
    assert button(app, "Ask").disabled


def test_missing_index_is_built_on_startup_with_progress(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert (tmp_path / "index" / "current").is_file()
    assert any("Index ready" in item.value for item in app.markdown)
    assert not button(app, "Ask").disabled
    assert any(item.value == 100 for item in app.progress)
    assert any("stStatusWidgetRunningIcon" in item.value for item in app.markdown)


@pytest.mark.parametrize("name", ["EMBEDDING_REUSE", "EMBEDDING_CPU_TUNE"])
def test_invalid_embedding_configuration_is_reported(
    repository, tmp_path, monkeypatch, fake_embeddings, name
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv(name, "invalid")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert any(f"{name} must be 0 or 1" in error.value for error in app.error)
    assert not (tmp_path / "index" / "current").exists()


def test_opt_in_cpu_tuning_is_used_for_missing_embeddings(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv("EMBEDDING_CPU_TUNE", "1")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    samples = []

    @contextmanager
    def tuning(backend, directory, *, enabled):
        assert backend is fake_embeddings
        assert directory == tmp_path / "index"
        assert enabled
        yield samples.append

    monkeypatch.setattr("repo_core.cpu_tuning.cpu_tuning_session", tuning)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert len(samples) == 1
    assert len(samples[0]) == 2
    assert (tmp_path / "index" / "current").exists()


def test_refresh_can_disable_embedding_reuse(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv("EMBEDDING_REUSE", "0")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    batches = []

    class CountingEmbeddings:
        def embed_documents(self, texts):
            batches.append(texts)
            return fake_embeddings.embed_documents(texts)

        def embed_query(self, text):
            return fake_embeddings.embed_query(text)

    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: CountingEmbeddings())
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    batches.clear()
    button(app, "Build / refresh index").click().run()
    assert not app.exception
    assert sum(map(len, batches)) == 2


def test_concurrent_sessions_build_missing_index_once(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    class TrackedLock:
        def __init__(self):
            self.lock = Lock()
            self.attempts_lock = Lock()
            self.second_attempt = Event()
            self.attempts = 0

        def __enter__(self):
            with self.attempts_lock:
                self.attempts += 1
                if self.attempts == 2:
                    self.second_attempt.set()
            self.lock.acquire()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            self.lock.release()

    tracked_lock = TrackedLock()
    monkeypatch.setattr("repo_core.indexing.INDEX_BUILD_LOCK", tracked_lock)
    build_started = Event()
    allow_build = Event()
    build_count_lock = Lock()
    build_count = 0
    real_build_index = build_index

    def blocked_build(*args, **kwargs):
        nonlocal build_count
        with build_count_lock:
            build_count += 1
        build_started.set()
        assert allow_build.wait(timeout=5)
        return real_build_index(*args, **kwargs)

    monkeypatch.setattr("repo_core.indexing.build_index", blocked_build)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(lambda: AppTest.from_file(str(APP_PATH)).run())
        assert build_started.wait(timeout=5)
        second = executor.submit(lambda: AppTest.from_file(str(APP_PATH)).run())
        assert tracked_lock.second_attempt.wait(timeout=5)
        allow_build.set()
        apps = (first.result(timeout=15), second.result(timeout=15))

    assert build_count == 1
    assert all(not app.exception for app in apps)
    assert all(any("Index ready" in item.value for item in app.markdown) for app in apps)


def test_failed_auto_build_waits_for_explicit_retry(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)

    def fail_build(*args, **kwargs):
        raise RuntimeError("embedding service unavailable")

    monkeypatch.setattr("repo_core.indexing.create_embeddings", fail_build)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert any("Index build failed" in item.value for item in app.error)
    app.run()
    assert sum("Index build failed" in item.value for item in app.error) == 1

    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    button(app, "Build / refresh index").click().run()
    assert not app.exception
    assert (tmp_path / "index" / "current").is_file()
    assert any("Index ready" in item.value for item in app.markdown)


@pytest.mark.parametrize("answer", ["Answer [1]", "![untrusted](https://example.invalid/leak) [1]"])
def test_saved_index_loads_without_scan_and_checks_before_answering(
    repository, tmp_path, monkeypatch, fake_embeddings, answer
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.retrieval.answer_question", lambda *args: answer)
    checks = []

    def tracked_check(root, metadata):
        checks.append(root)
        return index_is_current(root, metadata)

    monkeypatch.setattr("repo_core.scanner.index_is_current", tracked_check)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.run()
    assert not checks
    assert not button(app, "Ask").disabled

    app.text_area[0].set_value("How does telemetry work?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert checks == [repository, repository]
    assert any(answer in item.value for item in app.get("html"))
    assert not any(answer == item.value for item in app.markdown)
    timing_text = "\n".join(item.value for item in app.caption)
    for label in ("Repository check:", "Retrieval:", "Model response:", "Total:"):
        assert label in timing_text


def test_uncited_answer_has_separate_warning(repository, tmp_path, monkeypatch, fake_embeddings):
    from repo_core.retrieval import NO_CITATION_WARNING

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "repo_core.retrieval.answer_question",
        lambda *args: f"Uncited **answer**.\n\n{NO_CITATION_WARNING}",
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)

    assert not app.exception
    assert any("Uncited <strong>answer</strong>." in item.value for item in app.get("html"))
    assert not any(NO_CITATION_WARNING in item.value for item in app.get("html"))
    assert any(item.value == NO_CITATION_WARNING for item in app.warning)


@pytest.mark.parametrize("method", ["Semantic", "Keyword", "Hybrid", "Iterative"])
def test_answer_format_is_specific_to_submitted_search_method(
    repository, tmp_path, monkeypatch, fake_embeddings, method
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "repo_core.retrieval.iterative_search",
        fake_iterative_search,
    )
    calls = []

    def answer(_question, _sources, _generate):
        calls.append("narrative")
        return "MQTT [1]."

    monkeypatch.setattr("repo_core.retrieval.answer_question", answer)
    monkeypatch.setattr(
        "repo_core.retrieval.evaluate_evidence",
        lambda *args, **kwargs: calls.append("iterative")
        or ([1], "Telemetry arrives through MQTT [1].", []),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select(method).run()
    ask(app)

    assert not app.exception
    assert calls == ["iterative" if method == "Iterative" else "narrative"]
    assert any(item.value == "Answer" for item in app.subheader)
    if method == "Iterative":
        selectbox(app, "Search method").select("Semantic").run()
        assert any(item.value == "Answer" for item in app.subheader)


@pytest.mark.parametrize("no_sources", [True, False])
def test_iterative_empty_evidence_is_labeled_as_status(
    repository, tmp_path, monkeypatch, fake_embeddings, no_sources
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "repo_core.retrieval.iterative_search",
        lambda question, candidates, *args, **kwargs: fake_iterative_search(
            question, [] if no_sources else candidates, *args, **kwargs
        ),
    )
    if not no_sources:
        monkeypatch.setattr(
            "repo_core.retrieval.evaluate_evidence",
            lambda *args, **kwargs: ([], f"Insufficient evidence\n\n{NO_CITATION_WARNING}", []),
        )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert any(item.value == "Evidence status" for item in app.subheader)
    assert not any(item.value == "Answer" for item in app.subheader)
    expected = "No relevant source material was found." if no_sources else "Insufficient evidence"
    assert any(expected in item.value for item in app.get("html"))
    assert bool(app.warning) is not no_sources


def test_iterative_explanation_can_report_insufficient(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_core.retrieval import NO_CITATION_WARNING

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.retrieval.iterative_search", fake_iterative_search)
    monkeypatch.setattr(
        "repo_core.retrieval.evaluate_evidence",
        lambda *args, **kwargs: ([1], f"Insufficient evidence\n\n{NO_CITATION_WARNING}", []),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert any(item.value == "Evidence status" for item in app.subheader)
    assert any("Insufficient evidence" in item.value for item in app.get("html"))
    assert any("Unverified model assessment" in item.value for item in app.warning)
    assert any(item.label.startswith("Selected source") for item in app.expander)


def test_iterative_uses_schema_constrained_evidence_evaluation(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "repo_core.retrieval.iterative_search",
        fake_iterative_search,
    )
    requests = []

    class FakeChatOllama:
        def __init__(self, **kwargs):
            requests.append(kwargs)

        def invoke(self, prompt):
            if "Evidence options (JSON):" in prompt:
                return SimpleNamespace(content=evaluated_response(prompt, "Telemetry uses MQTT."))
            pytest.fail("Unexpected unstructured evidence call")

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert not app.error
    assert len(requests) == 1
    assert requests[0]["format"]["properties"]["claims"]["type"] == "array"
    assert all(request["num_predict"] == 2_048 for request in requests)
    assert any("Telemetry uses MQTT. [1]" in item.value for item in app.get("html"))
    evidence = next(item for item in app.expander if item.label.startswith("Supporting evidence"))
    assert not evidence.proto.expanded
    assert evidence.code


@pytest.mark.parametrize("search_method", ["Semantic", "Keyword", "Hybrid"])
@pytest.mark.parametrize("all_repositories", [False, True])
def test_search_displays_six_sources_with_nearby_doc_code_mix(
    repository, tmp_path, monkeypatch, fake_embeddings, search_method, all_repositories
):
    from repo_core.chunking import Chunk
    from repo_core.retrieval import Source

    if all_repositories:
        configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    else:
        configure_app(monkeypatch, repository, tmp_path)
        monkeypatch.setattr("urllib.request.urlopen", model_ready)
        monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    chunks = [Chunk(f"docs/guide{i}.md", 1, 1, f"source {i}") for i in range(5)]
    chunks += [
        Chunk("settings.yaml", 1, 1, "configuration"),
        Chunk("src/receiver.py", 1, 1, "code"),
    ]
    calls = []

    def retrieve(*_args, **kwargs):
        calls.append(kwargs["limit"])
        if all_repositories:
            return [
                Source("alpha" if index % 2 == 0 else "beta", chunk)
                for index, chunk in enumerate(chunks)
            ]
        return chunks

    def answer(_question, sources, _generate):
        assert [source.chunk for source in sources] == chunks[:4] + chunks[5:]
        return "Supported answer [6]"

    names = {
        "Semantic": "search_all" if all_repositories else "search",
        "Keyword": "keyword_search_all" if all_repositories else "keyword_search",
        "Hybrid": "hybrid_search_all" if all_repositories else "hybrid_search",
    }
    monkeypatch.setattr(f"repo_core.indexing.{names[search_method]}", retrieve)
    monkeypatch.setattr("repo_core.retrieval.answer_question", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select(search_method).run()
    ask(app)

    assert not app.exception
    assert not app.error
    assert calls == [7]
    source_labels = [item.label for item in app.expander if item.label.startswith("[")]
    assert len(source_labels) == 6
    assert any(label.startswith("[6]") and "src/receiver.py" in label for label in source_labels)


@pytest.mark.parametrize(
    ("model", "search_method", "thinking_supported"),
    [
        ("qwen3:8b", "Iterative", True),
        ("qwen3:8b", "Semantic", False),
        ("mimo-v2.6:9b", "Iterative", True),
        ("qwen2.5-coder:7b", "Iterative", False),
        ("ministral-3:8b", "Iterative", False),
    ],
)
def test_iterative_only_thinks_during_initial_planning(
    repository, tmp_path, monkeypatch, fake_embeddings, model, search_method, thinking_supported
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv("OLLAMA_MODELS", model)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: model_list(model))
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    requests = []

    class FakeChatOllama:
        def __init__(self, **kwargs):
            requests.append(kwargs)

        def invoke(self, prompt):
            if "Evidence options (JSON):" in prompt:
                return SimpleNamespace(content=evaluated_response(prompt, "Telemetry."))
            return SimpleNamespace(content="{}")

    def iterative(_question, candidates, generate, **kwargs):
        generate("initial assessment")
        generate("assessment")
        kwargs["intent_progress"]("Find evidence", ["direct evidence"], [])
        return candidates[:1]

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    monkeypatch.setattr("repo_core.retrieval.iterative_search", iterative)
    monkeypatch.setattr(
        "repo_core.retrieval.answer_question",
        lambda _question, _sources, generate, **_kwargs: generate("answer"),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Answer model").select(model).run()
    selectbox(app, "Search method").select(search_method).run()
    ask(app)

    assert not app.exception
    assert not app.error
    assert requests
    if thinking_supported:
        assert [request["reasoning"] for request in requests] == [True, False, False]
        assert [request["num_predict"] for request in requests] == [2_048, 1_024, 2_048]
    else:
        assert all("reasoning" not in request for request in requests)


def test_iterative_reports_structured_response_truncation(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    class FakeChatOllama:
        def __init__(self, **kwargs):
            pass

        def invoke(self, prompt):
            return SimpleNamespace(content="{", response_metadata={"done_reason": "length"})

    def iterative(_question, _candidates, generate, **kwargs):
        generate("initial assessment")
        pytest.fail("truncated response should not be accepted")

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    monkeypatch.setattr("repo_core.retrieval.iterative_search", iterative)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert any("truncated at the output token limit" in item.value for item in app.text)


def test_iterative_displays_ambiguous_source_as_code(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_core.chunking import Chunk
    from repo_core.retrieval import Source

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    ambiguous = Source("repo", Chunk("guide.md", 1, 1, 'content" [2] "more'))
    monkeypatch.setattr(
        "repo_core.retrieval.iterative_search",
        lambda question, candidates, *args, **kwargs: fake_iterative_search(
            question, [ambiguous], *args, **kwargs
        ),
    )

    class FakeChatOllama:
        def __init__(self, **kwargs):
            pass

        def invoke(self, prompt):
            if "Evidence options (JSON):" in prompt:
                return SimpleNamespace(content=evaluated_response(prompt, "Content is present."))
            pytest.fail("Unexpected unstructured evidence call")

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert not app.error
    assert any("Some source lines may be incomplete" in item.value for item in app.caption)
    evidence = next(item for item in app.expander if item.label.startswith("Supporting evidence"))
    assert evidence.code[0].value == ambiguous.chunk.text


@pytest.mark.parametrize("all_repositories", [False, True])
def test_iterative_progress_is_compact_and_persists(
    repository, tmp_path, monkeypatch, fake_embeddings, all_repositories
):
    if all_repositories:
        configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    else:
        configure_app(monkeypatch, repository, tmp_path)
        monkeypatch.setattr("urllib.request.urlopen", model_ready)
        monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    requests = []

    class FakeChatOllama:
        def __init__(self, **kwargs):
            requests.append(kwargs)

        def invoke(self, _prompt):
            return SimpleNamespace(content="{}")

    def iterative(_question, candidates, generate, **kwargs):
        kwargs["planning_progress"](0)
        generate("initial assessment")
        kwargs["intent_progress"]("<b>objective</b>", ["required"], ["distinction"])
        for number in range(1, 4):
            kwargs["progress"](number, ["<term>"] if number == 1 else [])
            if number < 3:
                kwargs["planning_progress"](number)
                generate("assessment")
                kwargs["gap_progress"](["<gap>"] if number == 1 else [])
        kwargs["stop_progress"]("round_limit")
        return candidates[:1]

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    monkeypatch.setattr("repo_core.retrieval.iterative_search", iterative)
    monkeypatch.setattr(
        "repo_core.retrieval.evaluate_evidence",
        lambda *args, **kwargs: ([], f"Insufficient evidence\n\n{NO_CITATION_WARNING}", []),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert len(requests) == 3
    assert set(requests[0]["format"]["properties"]) == {
        "objective",
        "required_evidence",
        "distinctions",
        "evidence",
        "missing",
        "next_terms",
        "stop_reason",
    }
    assert "evidence" in requests[1]["format"]["properties"]
    assert [request["num_predict"] for request in requests] == [2_048, 1_024, 1_024]
    status = [item.value for item in app.text if item.value.startswith("Iterative · Model calls:")]
    assert len(status) == 1
    assert "Model calls: 3 · Literal searches: 3" in status[0]
    assert "third-round results were not assessed" in status[0]
    details = next(item for item in app.expander if item.label == "Search details")
    assert not details.proto.expanded
    detail_text = [item.value for item in details.text]
    assert "Looking for (model interpretation): <b>objective</b>" in detail_text
    assert any("<term>" in value for value in detail_text)
    assert any("checking question anchors" in value for value in detail_text)
    assert "Outstanding evidence (model interpretation, last assessment): none" in detail_text
    assert not any("<gap>" in value for value in detail_text)
    app.run()
    status = [item for item in app.text if item.value.startswith("Iterative · Model calls:")]
    assert len(status) == 1
    assert next(item for item in app.expander if item.label == "Search details").text


def test_iterative_selected_evidence_warns_that_relevance_is_unverified(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_core.chunking import Chunk
    from repo_core.retrieval import Source

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "repo_core.retrieval.iterative_search",
        lambda question, _candidates, *args, **kwargs: fake_iterative_search(
            question,
            [
                Source("example", Chunk("a.md", 1, 1, "The preview is open.")),
                Source("example", Chunk("b.md", 1, 1, "The renderer uses RenderX.")),
            ],
            *args,
            **kwargs,
        )
        + [Source("example", Chunk("b.md", 1, 1, "The renderer uses RenderX."))],
    )

    class FakeChatOllama:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, prompt):
            if "Evidence options (JSON):" in prompt:
                return SimpleNamespace(content=evaluated_response(prompt, "The preview is open."))
            pytest.fail("Unexpected unstructured evidence call")

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    app.text_area[0].set_value("Which renderer is used?")
    next(b for b in app.button if b.label == "Ask").click().run()

    assert not app.exception
    assert any("The preview is open. [1]" in item.value for item in app.get("html"))
    assert any("relevance and support are not verified" in item.value for item in app.caption)


def test_iterative_evidence_is_displayed_literally(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "repo_core.retrieval.evaluate_evidence", lambda *args, **kwargs: ([1], "Answer [1]", [])
    )
    monkeypatch.setattr(
        "repo_core.retrieval.iterative_search",
        fake_iterative_search,
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    evidence = next(item for item in app.expander if item.label.startswith("Supporting evidence"))
    assert evidence.code[0].value.rstrip("\r") == "MQTT telemetry and HTTP polling."


def test_iterative_displays_all_evidence_and_literal_model_assessments(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_core.chunking import Chunk
    from repo_core.retrieval import Source
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    unsafe_reason = "<img src=x onerror=alert(1)> **untrusted**"
    unsafe_quote = "<script>alert(1)</script>"
    sources = [
        Source("first-repo", Chunk("a.md", 2, 3, "first expanded excerpt")),
        Source("other-repo", Chunk("b.py", 4, 5, "not cited")),
        Source("third-repo", Chunk("nested/c.py", 7, 9, "third expanded excerpt")),
    ]

    def answer(_worker, **_kwargs):
        result = AnswerResult(
            answer="Combined answer [3] [1]",
            sources=sources,
            details={
                "model_calls": 2,
                "rounds": [],
                "stage": "Complete",
                "objective": None,
                "required": [],
                "distinctions": [],
                "gaps": None,
                "candidate_assessments": [
                    {
                        "source": 3,
                        "supports": True,
                        "reason": unsafe_reason,
                        "quotes": [unsafe_quote],
                    },
                    {"source": 2, "supports": False, "reason": "Not relevant"},
                ],
            },
        )
        result.evidence_numbers = [3, 1]
        result.incomplete_source_numbers = [3]
        return result

    monkeypatch.setattr("repo_rag.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    evidence = [item for item in app.expander if item.label.startswith("Supporting evidence")]
    assert [item.label for item in evidence] == [
        "Supporting evidence [3] · third-repo · nested/c.py · lines 7-9",
        "Supporting evidence [1] · first-repo · a.md · lines 2-3",
    ]
    assert [item.code[0].value for item in evidence] == [
        "third expanded excerpt",
        "first expanded excerpt",
    ]
    assert evidence[0].warning and not evidence[1].warning
    details = next(item for item in app.expander if item.label == "Search details")
    assert f"Model selection · source [3] · cited: {unsafe_reason}" in [
        item.value for item in details.text
    ]
    assert "Model selection · source [2] · not cited: Not relevant" in [
        item.value for item in details.text
    ]
    assert not any(unsafe_reason in item.value for item in app.get("html"))
    assert [item.value for item in details.code] == [unsafe_quote]
    assert not any(unsafe_quote in item.value for item in app.get("html"))
    app.run()
    assert len([item for item in app.expander if item.label.startswith("Supporting evidence")]) == 2


def test_supporting_evidence_notes_missing_context(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "repo_core.retrieval.iterative_search",
        fake_iterative_search,
    )
    monkeypatch.setattr(
        "repo_core.retrieval.evaluate_evidence",
        lambda *args, **kwargs: ([1], "Answer [1]", []),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    evidence = next(item for item in app.expander if item.label.startswith("Supporting evidence"))
    assert any("wider context" in item.value for item in evidence.caption)


def test_iterative_expands_selected_indexed_chunk_before_explaining(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    text = "first\n" + "A" * 1100 + "\n" + "B" * 1100 + "\nend"
    (repository / "README.md").write_bytes(text.encode("utf-8"))
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def iterative(question, candidates, *args, **kwargs):
        middle = [item for item in candidates if item.chunk.path == "README.md"][1]
        return fake_iterative_search(question, [middle], *args, **kwargs)

    def evaluate(_question, sources, _generate, **_kwargs):
        assert sources[0].chunk.text == "A" * 1100 + "\n" + "B" * 1100 + "\n"
        return [1], "Answer [1]", []

    monkeypatch.setattr("repo_core.retrieval.iterative_search", iterative)
    monkeypatch.setattr("repo_core.retrieval.evaluate_evidence", evaluate)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert not app.error
    evidence = next(item for item in app.expander if item.label.startswith("Supporting evidence"))
    assert "lines 2-3" in evidence.label
    assert not evidence.warning


def test_retrieved_mermaid_source_gets_preview_and_keeps_citation(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    diagram = "```mermaid\nflowchart LR\n  A --> B\n```"
    (repository / "README.md").write_text(f"Architecture:\n{diagram}\n", encoding="utf-8")
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.retrieval.answer_question", lambda *args: "Flow [1]")
    previews = []
    monkeypatch.setattr("repo_rag.mermaid.render_mermaid_previews", previews.extend)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("What is the architecture?")
    button(app, "Ask").click().run()

    assert not app.exception
    assert len(previews) == 1
    assert previews[0].code == "flowchart LR\n  A --> B"
    assert "README.md" in previews[0].label
    assert any(item.value == "Mermaid diagram previews" for item in app.subheader)


def test_changed_repository_blocks_answer_until_rebuilt(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)

    def unexpected_embeddings(_):
        raise AssertionError("A stale index must not be queried")

    def unexpected_query(*args, **kwargs):
        raise AssertionError("A stale index must not be queried")

    monkeypatch.setattr("repo_core.indexing.create_embeddings", unexpected_embeddings)
    monkeypatch.setattr("repo_core.indexing.search", unexpected_query)
    monkeypatch.setattr("repo_core.retrieval.answer_question", unexpected_query)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    (repository / "README.md").write_text("Changed content", encoding="utf-8")

    app.text_area[0].set_value("How does telemetry work?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert any("Repository files changed" in item.value for item in app.warning)
    assert any("Open the sidebar" in item.value for item in app.warning)
    assert button(app, "Ask").disabled
    timing_text = "\n".join(item.value for item in app.caption)
    assert "Latest question timing (may be from another scope):" in timing_text
    assert "Repository check:" in timing_text and "Total:" in timing_text
    assert "Retrieval: not run" in timing_text and "Model response: not run" in timing_text


def test_empty_question_does_not_scan_or_query(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)

    def unexpected_work(*args, **kwargs):
        raise AssertionError("An empty question must not scan or query")

    monkeypatch.setattr("repo_core.scanner.scan_repository", unexpected_work)
    monkeypatch.setattr("repo_core.scanner.index_is_current", unexpected_work)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", unexpected_work)
    monkeypatch.setattr("repo_core.indexing.search", unexpected_work)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    button(app, "Ask").click().run()

    assert not app.exception
    assert any("Enter a question" in item.value for item in app.error)


def test_compact_question_form_preserves_multiline_input(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    questions = []

    def answer(question, sources, generate):
        questions.append(question)
        return "Answer [1]"

    monkeypatch.setattr("repo_core.retrieval.answer_question", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("How does telemetry work?\nInclude the transport.")
    button(app, "Ask").click().run()

    assert not app.exception
    assert questions == ["How does telemetry work?\nInclude the transport."]


def test_answer_formats_markdown_without_active_untrusted_content(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    answer = (
        "1. **Telemetry** uses `MQTT` [1].\n\n"
        "![image](https://example.invalid/leak) "
        "[link](https://example.invalid/) <https://example.invalid/> "
        '<img src="https://example.invalid/leak" onerror="alert(1)">\n\n'
        "[1]: https://example.invalid/"
    )
    monkeypatch.setattr("repo_core.retrieval.answer_question", lambda *args: answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("How does telemetry work?")
    button(app, "Ask").click().run()

    assert not app.exception
    html = app.get("html")[0].value
    assert "<strong>Telemetry</strong>" in html and "<code>MQTT</code>" in html
    assert "[1]: https://example.invalid/" in html

    class Tags(HTMLParser):
        def __init__(self):
            super().__init__()
            self.tags = []

        def handle_starttag(self, tag, attrs):
            self.tags.append((tag, attrs))

    parser = Tags()
    parser.feed(html)
    assert not any(tag in {"a", "img", "script", "iframe"} or attrs for tag, attrs in parser.tags)


@pytest.mark.parametrize("failure", ["runtime", "ollama"])
def test_model_failure_shows_error_and_elapsed_timings(
    repository, tmp_path, monkeypatch, fake_embeddings, failure
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def failed_model(*args):
        if failure == "ollama":
            from ollama import ResponseError

            raise ResponseError("![untrusted](https://example.invalid/leak)", 404)
        raise RuntimeError("model failed")

    monkeypatch.setattr("repo_core.retrieval.answer_question", failed_model)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("How?")
    button(app, "Ask").click().run()

    assert not app.exception
    if failure == "ollama":
        assert any("![untrusted](https://example.invalid/leak)" in item.value for item in app.text)
        assert not any("example.invalid" in item.value for item in app.markdown)
    else:
        assert any("model failed" in item.value for item in app.text)
    assert any("Total:" in item.value and "Model response:" in item.value for item in app.caption)


@pytest.mark.parametrize("stage", ["check", "retrieval"])
def test_early_failure_shows_skipped_timing_phases(
    repository, tmp_path, monkeypatch, fake_embeddings, stage
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def failed(*args, **kwargs):
        raise RuntimeError("phase failed")

    if stage == "check":
        monkeypatch.setattr("repo_core.scanner.index_is_current", failed)
    else:
        monkeypatch.setattr("repo_core.indexing.search", failed)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("How?")
    button(app, "Ask").click().run()

    assert not app.exception
    assert any("phase failed" in item.value for item in app.text)
    timing_text = "\n".join(item.value for item in app.caption)
    assert "Model response: not run" in timing_text
    assert "Repository check:" in timing_text and "Total:" in timing_text
    assert ("Retrieval: not run" in timing_text) == (stage == "check")


def configure_multiple(monkeypatch, tmp_path, fake_embeddings, *, build=True):
    root = tmp_path / "repositories"
    root.mkdir()
    for label in ("alpha", "beta"):
        path = root / label
        path.mkdir()
        subprocess.run(["git", "init", "-q", str(path)], check=True)
        (path / "README.md").write_text(f"{label} MQTT controller\n", encoding="utf-8")
    configure_app(monkeypatch, root, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    repositories = discover_repositories(root)
    if build:
        for repository in repositories:
            build_index(
                scan_repository(repository.path),
                repository.path,
                index_directory(tmp_path / "index", repository),
                MODEL,
                fake_embeddings,
            )
    return repositories


def ask(app):
    app.text_area[0].set_value("How does the MQTT controller work?")
    button(app, "Ask").click().run()


def test_stop_discards_late_result_and_waits_for_worker(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()
    calls = []

    def blocked_answer(worker, **kwargs):
        calls.append(kwargs["question"])
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Late answer")

    monkeypatch.setattr("repo_rag.answer_worker.answer", blocked_answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]
        assert job["worker"].lease_timeout_seconds == 120
        heartbeats = []
        heartbeat = job["worker"].heartbeat

        def track_heartbeat():
            heartbeats.append(1)
            heartbeat()

        monkeypatch.setattr(job["worker"], "heartbeat", track_heartbeat)
        assert button(app, "Stop")
        assert app.text_area[0].value == "How does the MQTT controller work?"
        assert button(app, "Build / refresh index").disabled
        assert button(app, "Load model").disabled
        assert button(app, "Recheck model").disabled
        assert any('stStatusWidget"]:has(' in item.value for item in app.markdown)
        button(app, "Stop").click().run()
        assert button(app, "Stopping...").disabled
        assert heartbeats
        assert app.text_area[0].value == "How does the MQTT controller work?"
        assert any("waiting for the local worker to finish" in item.value for item in app.info)
        with monkeypatch.context() as blocked:
            blocked.setattr(
                "repo_core.indexing.load_index",
                lambda *args, **kwargs: pytest.fail("active rerun must not reload the index"),
            )
            blocked.setattr(
                "urllib.request.urlopen",
                lambda *args, **kwargs: pytest.fail("active rerun must not contact Ollama"),
            )
            previous_heartbeats = len(heartbeats)
            selectbox(app, "Search method").select("Hybrid").run()
            assert len(heartbeats) > previous_heartbeats
            assert not app.exception
            assert app.text_area[0].value == "How does the MQTT controller work?"
        assert app.session_state["answer_job"]["worker"] is job["worker"]
        assert len(calls) == 1
        release.set()
        assert job["worker"]._done.wait(5)
        app.run()
        assert not button(app, "Ask").disabled
        assert "last_answer" not in app.session_state
        assert app.text_area[0].value == "How does the MQTT controller work?"
        assert any(
            item.value == "Cancellation requested; backend termination is unconfirmed."
            for item in app.info
        )
        assert not any('stStatusWidget"]:has(' in item.value for item in app.markdown)
        app.text_area[0].set_value("How is telemetry received?")
        button(app, "Ask").click().run()
        if "answer_job" in app.session_state:
            assert app.session_state["answer_job"]["worker"]._done.wait(5)
            app.run()
        assert app.session_state["last_answer"][4] == "Late answer"
        assert calls == ["How does the MQTT controller work?", "How is telemetry received?"]
    finally:
        release.set()


def test_stale_stop_promotes_answer_that_already_finished(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Completed answer")

    monkeypatch.setattr("repo_rag.answer_worker.answer", blocked_answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]
        assert button(app, "Stop")
        release.set()
        assert job["worker"]._done.wait(5)
        button(app, "Stop").click().run()
        assert app.session_state["last_answer"][4] == "Completed answer"
        assert "last_search_failure" not in app.session_state
        assert "answer_notice" not in app.session_state
        assert not button(app, "Ask").disabled
    finally:
        release.set()


def test_prior_answer_and_stopped_request_timings_are_distinguished(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    calls = []
    started, release = Event(), Event()

    def answer(worker, **kwargs):
        calls.append(kwargs["question"])
        if len(calls) == 1:
            return AnswerResult(answer="First answer", timings={"Total": 1.0})
        worker.publish(AnswerResult(timings={"Total": 2.0}))
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Discarded answer")

    monkeypatch.setattr("repo_rag.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert app.session_state["last_answer"][4] == "First answer"
    app._manual_answer = True
    try:
        app.text_area[0].set_value("Second request")
        button(app, "Ask").click().run()
        assert started.wait(5)
        job = app.session_state["answer_job"]
        assert any(
            item.value == "Previous answer; a new request is in progress." for item in app.warning
        )
        assert not any("request timing:" in item.value for item in app.caption)
        assert any(
            "Stopping can take time" in item.value
            and "backend termination is unconfirmed" in item.value
            for item in app.caption
        )
        button(app, "Stop").click().run()
        release.set()
        assert job["worker"]._done.wait(5)
        app.run()
        assert app.session_state["last_answer"][4] == "First answer"
        assert any(
            item.value == "Previous answer; the latest request was stopped." for item in app.warning
        )
        assert any(
            item.value.startswith("Stopped request timing:") and "Total: 2.00s" in item.value
            for item in app.caption
        )
        assert any(
            item.value.startswith("Timed request:") and item.value.endswith("Second request")
            for item in app.text
        )
        button(app, "Clear answer").click().run()
        assert "last_question_timings" not in app.session_state
        assert "last_question_timing_request" not in app.session_state
        assert not any("request timing:" in item.value for item in app.caption)
    finally:
        release.set()


@pytest.mark.parametrize("stage_is_stop", [False, True])
def test_iterative_stop_stage_remains_visible_without_duplication(
    repository, tmp_path, monkeypatch, fake_embeddings, stage_is_stop
):
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()
    stop_stage = "Iterative search stopped: third-round results were not assessed"

    def answer(worker, **_kwargs):
        worker.publish(
            AnswerResult(
                phase="Model response",
                details={
                    "stage": stop_stage if stage_is_stop else "Selecting quoted evidence",
                    "stop_stage": stop_stage,
                    "model_calls": 3,
                    "rounds": [(1, []), (2, []), (3, [])],
                    "objective": None,
                    "required": [],
                    "distinctions": [],
                    "gaps": None,
                },
            )
        )
        started.set()
        assert release.wait(10)
        raise ValueError("Synthetic failure")

    monkeypatch.setattr("repo_rag.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]
        app.run()
        assert sum(stop_stage in item.value for item in app.text) == 1
        release.set()
        assert job["worker"]._done.wait(5)
        app.run()
        assert sum(stop_stage in item.value for item in app.text) == 1
    finally:
        release.set()


def test_stopped_retry_does_not_display_previous_failure(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    calls = []
    started, release = Event(), Event()

    def answer(worker, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            worker.publish(
                AnswerResult(
                    details={
                        "stage": "Failed planning",
                        "stop_stage": (
                            "Iterative search stopped: the round limit; "
                            "third-round results were not assessed"
                        ),
                        "model_calls": 1,
                        "rounds": [],
                        "objective": "Find the setting",
                        "required": ["setting location"],
                        "distinctions": [],
                        "gaps": ["setting location"],
                    },
                    timings={"Total": 3.0},
                )
            )
            raise ValueError("Previous planning failure")
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Discarded")

    monkeypatch.setattr("repo_rag.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)
    assert app.session_state["last_search_failure"] == "Previous planning failure"
    assert "last_failed_iterative_details" in app.session_state
    assert any("Request failed; last stage: Failed planning" in item.value for item in app.text)
    assert any("third-round results were not assessed" in item.value for item in app.text)
    details = next(item for item in app.expander if item.label == "Search details")
    assert any(
        "Outstanding evidence (model interpretation, last assessment): setting location"
        == item.value
        for item in details.text
    )
    assert any(item.value.startswith("Failed request: ") for item in app.text)
    app.text_area[0].set_value("A different question").run()
    assert any(
        item.value.startswith("Failed request: ")
        and "How does the MQTT controller work?" in item.value
        for item in app.text
    )
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]
        assert "last_search_failure" not in app.session_state
        assert "last_failed_iterative_details" not in app.session_state
        assert "last_question_timings" not in app.session_state
        assert not app.error
        assert not any("Search failed" in item.value for item in app.text)
        assert not any("setting location" in item.value for item in app.text)
        button(app, "Stop").click().run()
        release.set()
        assert job["worker"]._done.wait(5)
        app.run()
        assert "last_search_failure" not in app.session_state
        assert "last_failed_iterative_details" not in app.session_state
        assert not app.error
        assert not any("Previous planning failure" in item.value for item in app.text)
    finally:
        release.set()


def test_start_failure_does_not_relabel_previous_success_timings(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def answer(worker, **kwargs):
        result = AnswerResult(answer="Previous answer", timings={"Total": 42.0})
        worker.publish(result)
        return result

    monkeypatch.setattr("repo_rag.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert app.session_state["last_question_timings"] == {"Total": 42.0}

    def busy(worker):
        raise RuntimeError("The assistant is busy.")

    monkeypatch.setattr("repo_rag.answer_worker.AnswerWorker.start", busy)
    ask(app)
    assert app.session_state["last_answer"][4] == "Previous answer"
    assert app.session_state["last_search_failure"] == "The assistant is busy."
    assert "last_question_timings" not in app.session_state
    assert "last_question_timing_request" not in app.session_state
    assert not any("timing:" in item.value.lower() for item in app.caption)
    app.text_area[0].set_value("Changed after failure").run()
    assert any(
        item.value.startswith("Failed request: ")
        and "How does the MQTT controller work?" in item.value
        for item in app.text
    )


def test_dismiss_first_request_failure_clears_request_details(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def busy(_worker):
        raise RuntimeError("The assistant is busy.")

    monkeypatch.setattr("repo_rag.answer_worker.AnswerWorker.start", busy)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert any(item.value.startswith("Failed request: ") for item in app.text)
    button(app, "Dismiss error").click().run()
    assert "last_search_failure" not in app.session_state
    assert "last_search_failure_request" not in app.session_state
    assert not any(item.value.startswith("Failed request: ") for item in app.text)


@pytest.mark.parametrize("change", ["scope", "index", "files"])
def test_active_answer_is_not_promoted_after_scope_or_index_changes(
    tmp_path, monkeypatch, fake_embeddings, change
):
    from repo_rag.answer_worker import AnswerResult

    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    started, release = Event(), Event()

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Obsolete answer")

    monkeypatch.setattr("repo_rag.answer_worker.answer", blocked_answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]
        if change == "scope":
            selectbox(app, "Repository").select("alpha").run()
            assert job["cancelled"]
        elif change == "index":
            repo = repositories[0]
            build_index(
                scan_repository(repo.path),
                repo.path,
                index_directory(tmp_path / "index", repo),
                MODEL,
                fake_embeddings,
            )
        else:
            (repositories[0].path / "README.md").write_text("Changed files\n", encoding="utf-8")
        release.set()
        assert job["worker"]._done.wait(5)
        if change == "index":
            fragment = app._fragment_storage.resolve_target("question_panel")[0]
            app._run(fragment_id=fragment)
        else:
            app.run()
        assert "last_answer" not in app.session_state
        if change != "scope":
            assert "changed" in app.session_state["last_search_failure"].lower()
        else:
            assert any("termination is unconfirmed" in item.value for item in app.info)
    finally:
        release.set()


def test_worker_capacity_failure_is_reported(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def busy(_worker):
        raise RuntimeError("The assistant is busy. Wait for another answer to finish.")

    monkeypatch.setattr("repo_rag.answer_worker.AnswerWorker.start", busy)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.session_state["answer_notice"] = (
        "Cancellation requested; backend termination is unconfirmed."
    )
    ask(app)
    assert "answer_job" not in app.session_state
    assert any("assistant is busy" in item.value for item in app.text)
    assert not button(app, "Ask").disabled
    assert "answer_notice" not in app.session_state
    assert not any("Cancellation requested" in item.value for item in app.info)


@pytest.mark.parametrize("previous_answer", [False, True])
def test_partial_worker_start_failure_waits_for_worker(
    repository, tmp_path, monkeypatch, fake_embeddings, previous_answer
):
    from repo_rag.answer_worker import AnswerResult, AnswerWorker

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()
    start = AnswerWorker.start

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Late answer")

    def partial_start(worker):
        start(worker)
        assert started.wait(5)
        worker.cancel()
        raise RuntimeError("lease monitor failed")

    monkeypatch.setattr("repo_rag.answer_worker.answer", blocked_answer)
    monkeypatch.setattr(AnswerWorker, "start", partial_start)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    if previous_answer:
        app.session_state["last_answer"] = (
            "repository",
            "Semantic",
            "phi4",
            "Previous question",
            "Previous answer",
            [],
        )
    app._manual_answer = True
    try:
        ask(app)
        job = app.session_state["answer_job"]
        assert job["cancelled"]
        assert button(app, "Stopping...").disabled
        assert "lease monitor failed" in app.session_state["last_search_failure"]
        assert any("lease monitor failed" in item.value for item in app.text)
        if previous_answer:
            assert button(app, "Clear answer").disabled
            assert any(
                item.value
                == "Previous answer; the latest request failed to start. Cleanup is in progress."
                for item in app.warning
            )
        release.set()
        assert job["worker"]._done.wait(5)
        app.run()
        assert not button(app, "Ask").disabled
        assert any("lease monitor failed" in item.value for item in app.text)
        assert app.session_state["latest_answer_attempt"] == "failed"
        assert not any("latest request was stopped" in item.value for item in app.warning)
        if previous_answer:
            assert app.session_state["last_answer"][4] == "Previous answer"
            assert not button(app, "Clear answer").disabled
            assert any(
                item.value == "Previous answer; the latest request failed." for item in app.warning
            )
        else:
            assert "last_answer" not in app.session_state
    finally:
        release.set()


@pytest.mark.parametrize("finished_before_poll", [False, True])
def test_expired_worker_lease_is_reported_as_cancellation(
    repository, tmp_path, monkeypatch, fake_embeddings, finished_before_poll
):
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Late answer")

    monkeypatch.setattr("repo_rag.answer_worker.answer", blocked_answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]
        job["worker"].cancel()
        if finished_before_poll:
            release.set()
            assert job["worker"]._done.wait(5)
        app.run()
        assert any(
            "session lease expired" in item.value and "termination is unconfirmed" in item.value
            for item in app.info
        )
        if not finished_before_poll:
            assert button(app, "Stopping...").disabled
            assert app.session_state["answer_job"]["cancelled"]
            release.set()
            assert job["worker"]._done.wait(5)
            app.run()
        assert not button(app, "Ask").disabled
        assert "last_search_failure" not in app.session_state
        assert "last_answer" not in app.session_state
        assert app.text_area[0].value == "How does the MQTT controller work?"
    finally:
        release.set()


def test_worker_progress_and_cancellation_are_session_local(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from time import perf_counter

    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    release = Event()
    started = [Event(), Event()]
    calls = []

    def blocked_answer(worker, **kwargs):
        number = len(calls)
        calls.append(worker)
        started[number].set()
        worker.publish(
            AnswerResult(
                phase="Retrieval",
                started=perf_counter(),
                details={
                    "model_calls": 1,
                    "stage": "Searching literal round 1",
                    "objective": None,
                    "required": [],
                    "distinctions": [],
                    "rounds": [(1, ["telemetry"])],
                    "gaps": None,
                },
            )
        )
        assert release.wait(10)
        return AnswerResult(answer="Other session answer")

    monkeypatch.setattr("repo_rag.answer_worker.answer", blocked_answer)
    first = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    second = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    first._manual_answer = second._manual_answer = True
    try:
        selectbox(first, "Search method").select("Iterative").run()
        ask(first)
        assert started[0].wait(5)
        first.run()
        assert any("Searching literal round 1" in item.value for item in first.text)
        ask(second)
        assert started[1].wait(5)
        button(first, "Stop").click().run()
        assert button(first, "Stopping...").disabled
        assert button(second, "Stop")
        release.set()
        assert all(worker._done.wait(5) for worker in calls)
        first.run()
        second.run()
        assert "last_answer" not in first.session_state
        assert second.session_state["last_answer"][4] == "Other session answer"
    finally:
        release.set()


def test_unavailable_repository_cancels_the_active_worker(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Obsolete answer")

    monkeypatch.setattr("repo_rag.answer_worker.answer", blocked_answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]

        def unavailable(*args, **kwargs):
            raise OSError("repository disappeared")

        monkeypatch.setattr("repo_core.repository.discover_repositories", unavailable)
        app.run()
        assert job["cancelled"]
        assert any("termination is unconfirmed" in item.value for item in app.info)
        release.set()
        assert job["worker"]._done.wait(5)
        app.run()
        assert "answer_job" not in app.session_state
        assert "last_answer" not in app.session_state
    finally:
        release.set()


def test_worker_loads_shared_embeddings_without_streamlit_context(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from streamlit.runtime.scriptrunner import get_script_run_ctx

    from repo_rag.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    contexts = []

    def create(_model):
        contexts.append(get_script_run_ctx(suppress_warning=True))
        return fake_embeddings

    def work(worker, **kwargs):
        kwargs["get_embeddings"]()
        return AnswerResult(answer="Answer")

    monkeypatch.setattr("repo_core.indexing.create_embeddings", create)
    monkeypatch.setattr("repo_rag.answer_worker.answer", work)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    ask(app)
    assert contexts == [None]
    assert app.session_state["last_answer"][4] == "Answer"


def test_all_repositories_never_automatically_builds_and_single_builds_only_selected(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=False)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert app.selectbox[0].value == "All repositories"
    assert button(app, "Build / refresh index").disabled
    assert button(app, "Ask").disabled
    assert not (tmp_path / "index").exists()

    app.selectbox[0].select("alpha").run()
    assert not app.exception
    assert (index_directory(tmp_path / "index", repositories[0]) / "current").is_file()
    assert not index_directory(tmp_path / "index", repositories[1]).exists()
    assert not (tmp_path / "index" / "current").exists()
    assert not button(app, "Ask").disabled


def test_all_repositories_checks_every_index_before_search_and_displays_repository_sources(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    checks = []
    events = []
    from repo_core.indexing import search_all

    def check(root, metadata):
        checks.append(root)
        events.append("check")
        return index_is_current(root, metadata)

    def retrieve(*args, **kwargs):
        assert checks == [repo.path for repo in repositories]
        events.append("search")
        return search_all(*args, **kwargs)

    def answer(question, sources, generate):
        assert {source.repository for source in sources} == {"alpha", "beta"}
        events.append("answer")
        return "Both repositories [1]"

    monkeypatch.setattr("repo_core.scanner.index_is_current", check)
    monkeypatch.setattr("repo_core.indexing.search_all", retrieve)
    monkeypatch.setattr("repo_core.retrieval.answer_question", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not checks
    ask(app)

    assert not app.exception
    assert events == ["check", "check", "search", "answer", "check", "check"]
    assert any("alpha" in item.label and "README.md" in item.label for item in app.expander)
    assert any("beta" in item.label and "README.md" in item.label for item in app.expander)


@pytest.mark.parametrize("failure", ["missing", "corrupt", "stale", "check"])
def test_all_repositories_blocks_partial_answers(tmp_path, monkeypatch, fake_embeddings, failure):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    beta = repositories[1]
    directory = index_directory(tmp_path / "index", beta)

    def unexpected_work(*args, **kwargs):
        raise AssertionError("An incomplete scope must never retrieve or generate")

    monkeypatch.setattr("repo_core.indexing.search_all", unexpected_work)
    monkeypatch.setattr("repo_core.indexing.search", unexpected_work)
    monkeypatch.setattr("repo_core.retrieval.answer_question", unexpected_work)
    if failure == "missing":
        (directory / "current").unlink()
    elif failure == "corrupt":
        (directory / "current").write_text("invalid", encoding="utf-8")
    elif failure == "check":

        def failed_check(root, metadata):
            if root == beta.path:
                raise OSError("permission denied")
            return True

        monkeypatch.setattr("repo_core.scanner.index_is_current", failed_check)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    if failure in ("stale", "check"):
        (beta.path / "README.md").write_text("Changed content", encoding="utf-8")
        ask(app)
    assert not app.exception
    messages = [
        item.value for group in (app.error, app.info, app.warning, app.text) for item in group
    ]
    assert (
        any("beta" in message and "Build / refresh index" in message for message in messages)
        or failure == "stale"
        and any("beta" in message and "refresh the index" in message for message in messages)
    )
    if failure != "check":
        assert button(app, "Ask").disabled


def test_repository_build_errors_and_initial_attempts_are_isolated(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=False)
    from repo_core.indexing import build_index as real_build

    attempts = []

    def fail_alpha(scan, root, *args, **kwargs):
        attempts.append(root.name)
        if root.name == "alpha":
            raise RuntimeError("alpha embedding failure")
        return real_build(scan, root, *args, **kwargs)

    monkeypatch.setattr("repo_core.indexing.build_index", fail_alpha)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.selectbox[0].select("alpha").run()
    assert any("alpha embedding failure" in item.value for item in app.error)
    app.selectbox[0].select("beta").run()
    assert not app.exception
    assert not app.error
    assert not button(app, "Ask").disabled
    app.selectbox[0].select("alpha").run()
    assert attempts == ["alpha", "beta"]
    assert any("alpha embedding failure" in item.value for item in app.error)
    assert not index_directory(tmp_path / "index", repositories[0]).exists()


def test_unsynced_managed_repository_has_explicit_action_and_blocks_all(
    tmp_path, monkeypatch, fake_embeddings
):
    root = tmp_path / "managed"
    root.mkdir()
    configure_app(monkeypatch, root, tmp_path)
    monkeypatch.setenv(
        "REPOSITORY_URLS", "https://github.com/example/alpha,https://github.com/example/beta"
    )
    monkeypatch.setattr("urllib.request.urlopen", model_ready)

    def unexpected_work(*args, **kwargs):
        raise AssertionError("Unsynced repositories must not be scanned or embedded")

    monkeypatch.setattr("repo_core.scanner.scan_repository", unexpected_work)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", unexpected_work)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert button(app, "Ask").disabled
    assert any(
        "example/beta" in item.value and "repository-sync" in item.value for item in app.error
    )
    app.selectbox[0].select("example/beta").run()
    assert not app.exception
    assert button(app, "Build / refresh index").disabled
    assert any("not synced" in item.value for item in app.error)


def test_managed_single_repository_keeps_legacy_index_directory(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    url = "https://github.com/example/alpha"
    subprocess.run(
        ["git", "-C", str(repository), "remote", "add", "origin", url],
        check=True,
    )
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv("REPOSITORY_URL", url)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert app.selectbox[0].value == "example/alpha"
    assert (tmp_path / "index" / "current").is_file()


def test_stale_repository_does_not_block_another_single_repository(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    monkeypatch.setattr("repo_core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    (repositories[0].path / "README.md").write_text("Changed MQTT content", encoding="utf-8")
    ask(app)
    assert button(app, "Ask").disabled

    app.selectbox[0].select("beta").run()
    assert not app.exception
    assert not button(app, "Ask").disabled
    ask(app)
    assert any("Answer [1]" in item.value for item in app.get("html"))

    app.selectbox[0].select("alpha").run()
    assert button(app, "Ask").disabled
    button(app, "Build / refresh index").click().run()
    assert not app.exception
    assert not button(app, "Ask").disabled
    app.selectbox[0].select("All repositories").run()
    ask(app)
    assert not app.exception
    assert any("Answer [1]" in item.value for item in app.get("html"))


def test_one_repository_in_managed_list_uses_namespaced_index(
    tmp_path, monkeypatch, fake_embeddings
):
    root = tmp_path / "managed"
    root.mkdir()
    configure_app(monkeypatch, root, tmp_path)
    url = "https://github.com/example/alpha"
    monkeypatch.setenv("REPOSITORY_URLS", url)
    repository = discover_repositories(root, urls=url)[0]
    repository.path.mkdir()
    subprocess.run(["git", "init", "-q", str(repository.path)], check=True)
    subprocess.run(
        ["git", "-C", str(repository.path), "remote", "add", "origin", url],
        check=True,
    )
    (repository.path / "README.md").write_text("MQTT controller", encoding="utf-8")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert (index_directory(tmp_path / "index", repository) / "current").is_file()
    assert not (tmp_path / "index" / "current").exists()


@pytest.mark.parametrize("data", [b"[]", b'{"models":[null]}', b'{"models":{}}'])
def test_malformed_model_status_is_reported(
    repository, tmp_path, monkeypatch, fake_embeddings, data
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: BytesIO(data))
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert any("Invalid model list" in item.value for item in app.text)
    assert button(app, "Ask").disabled


def test_answer_survives_switch_with_scope_and_can_be_cleared(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    monkeypatch.setattr("repo_core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    app.text_area[0].set_value("A different question").run()
    app.selectbox[0].select("alpha").run()
    assert any("Answer [1]" in item.value for item in app.get("html"))
    assert any(item.value == "How does the MQTT controller work?" for item in app.text)
    assert not any(item.label == "Answered question" for item in app.expander)
    assert any("Semantic · All repositories" in item.value for item in app.text)
    button(app, "Clear answer").click().run()
    assert not any("Answer [1]" in item.value for item in app.get("html"))


def test_scope_index_size_limit_blocks_partial_answer(tmp_path, monkeypatch, fake_embeddings):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    from repo_core.indexing import index_storage_size

    size = index_storage_size(index_directory(tmp_path / "index", repositories[0]))
    monkeypatch.setattr("repo_core.indexing.MAX_SCOPE_INDEX_BYTES", size)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert button(app, "Ask").disabled
    assert any("scope exceeds the index size limit" in item.value for item in app.error)


def test_skips_remain_visible_after_rerun(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    (repository / "binary.md").write_bytes(b"\0")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.run()
    assert not app.exception
    assert any("files skipped" in item.value for item in app.markdown)
    assert any(item.value.startswith("binary.md: binary") for item in app.text)


def test_sidebar_keeps_index_warnings_above_model_and_details_below(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    (repository / "binary.md").write_bytes(b"\0")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    elements = list(app.sidebar)

    def position(predicate):
        return next(index for index, element in enumerate(elements) if predicate(element))

    ready = position(lambda element: "Index ready" in str(getattr(element, "value", "")))
    warning = position(lambda element: "files skipped" in str(getattr(element, "value", "")))
    model = position(lambda element: getattr(element, "value", None) == "Model")
    search = position(lambda element: getattr(element, "label", None) == "Search method")
    index = position(lambda element: getattr(element, "value", None) == "Index")
    details = position(lambda element: str(getattr(element, "value", "")).startswith("Indexed:"))
    refresh = position(lambda element: getattr(element, "label", None) == "Build / refresh index")
    assert ready < model and warning < model < search < index < details < refresh
    dropdown = selectbox(app, "Search method").proto
    modes = dropdown.DESCRIPTOR.fields_by_name["filter_mode"].enum_type.values_by_number
    assert modes[dropdown.filter_mode].name == "FILTER_MODE_NONE"
    assert "Lockfiles may still be selected" in dropdown.help


def test_secret_skips_are_visible_when_no_files_can_be_indexed(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    for path in (repository / "README.md", repository / "module.cs"):
        path.write_text('api_key = "synthetic-value-1234"', encoding="utf-8")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.run()
    assert not app.exception
    assert any("No indexable text" in item.value for item in app.error)
    assert any(item.value == "README.md: suspected secret" for item in app.text)
    assert not (tmp_path / "index" / "current").exists()


def test_model_recheck_clears_cached_status(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: BytesIO(b"[]"))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert button(app, "Ask").disabled
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    button(app, "Recheck model").click().run()
    assert not app.exception
    assert not button(app, "Ask").disabled


def test_load_selected_model_refreshes_allocation_only_on_explicit_action(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv("OLLAMA_URL", "http://ollama:11434")
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    running = []
    requests_made = []

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            return BytesIO(json.dumps({"models": running}).encode())
        return model_list("phi4:latest", "other:latest")

    def preload(url, **kwargs):
        requests_made.append((url, kwargs))
        running.append({"name": "other:latest", "size": 100, "size_vram": 100})
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"done": True, "done_reason": "load"},
        )

    monkeypatch.setattr("urllib.request.urlopen", ollama_response)
    monkeypatch.setattr("requests.post", preload)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Answer model").select("other:latest").run()
    button(app, "Recheck model").click().run()
    assert not requests_made
    assert any(item.value.endswith("Not loaded") for item in app.caption)

    button(app, "Load model").click().run()

    assert not app.exception
    assert requests_made == [
        (
            "http://ollama:11434/api/generate",
            {"json": {"model": "other:latest", "stream": False}, "timeout": (5, 120)},
        )
    ]
    assert any(item.value == "Model allocation (last checked): GPU" for item in app.caption)


@pytest.mark.parametrize("model_status_response", [b'{"models":[]}', b"[]"])
def test_load_disabled_when_selected_model_unavailable(
    repository, tmp_path, monkeypatch, fake_embeddings, model_status_response
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *args, **kwargs: BytesIO(model_status_response)
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert button(app, "Load model").disabled


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (requests.Timeout("preload timed out"), "preload timed out"),
        (requests.HTTPError("404 model missing"), "404 model missing"),
        ({"done": False}, "Invalid Ollama model-load response"),
        ({"done": True, "done_reason": "load", "error": "load failed"}, "load failed"),
    ],
)
def test_model_load_failure_is_visible_and_refreshes_allocation(
    repository, tmp_path, monkeypatch, fake_embeddings, failure, message
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    running = []

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            return BytesIO(json.dumps({"models": running}).encode())
        return model_ready()

    def preload(*args, **kwargs):
        running.append({"name": "phi4:latest", "size": 100, "size_vram": 0})
        if isinstance(failure, Exception):
            raise failure
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: failure)

    monkeypatch.setattr("urllib.request.urlopen", ollama_response)
    monkeypatch.setattr("requests.post", preload)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert any(item.value.endswith("Not loaded") for item in app.caption)
    button(app, "Load model").click().run()

    assert not app.exception
    assert any("Could not load the selected model" in item.value for item in app.error)
    assert any(message in item.value for item in app.text)
    assert any(item.value == "Model allocation (last checked): CPU" for item in app.caption)
    assert any("may still finish loading" in item.value for item in app.caption) == isinstance(
        failure, requests.Timeout
    )


@pytest.mark.parametrize(
    ("models", "expected"),
    [
        ([], "Not loaded"),
        ([{"name": "other:latest", "size": 100, "size_vram": 100}], "Not loaded"),
        ([{"name": "phi4:latest", "size": 100, "size_vram": 0}], "CPU"),
        ([{"name": "phi4:latest", "size": 100, "size_vram": 100}], "GPU"),
        ([{"name": "phi4:latest", "size": 100, "size_vram": 25}], "Mixed CPU/GPU"),
        ([{"name": "phi4:latest", "size": 100}], "Unknown"),
        ([{"name": "phi4:latest", "size": 0, "size_vram": 0}], "Unknown"),
    ],
)
def test_current_model_allocation(
    repository, tmp_path, monkeypatch, fake_embeddings, models, expected
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            return BytesIO(json.dumps({"models": models}).encode())
        return model_ready()

    monkeypatch.setattr("urllib.request.urlopen", ollama_response)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert any(item.value == f"Model allocation (last checked): {expected}" for item in app.caption)
    assert not button(app, "Ask").disabled
    if expected == "Unknown":
        assert any("Could not check model allocation" in item.value for item in app.text)


def test_allocation_refreshes_after_question_and_on_recheck(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    models = []

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            return BytesIO(json.dumps({"models": models}).encode())
        return model_ready()

    def answer(*args):
        models.append({"name": "phi4:latest", "size": 100, "size_vram": 100})
        return "Answer [1]"

    monkeypatch.setattr("urllib.request.urlopen", ollama_response)
    monkeypatch.setattr("repo_core.retrieval.answer_question", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert any(item.value == "Model allocation (last checked): Not loaded" for item in app.caption)

    app.text_area[0].set_value("How does telemetry work?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert any(item.value == "Model allocation (last checked): GPU" for item in app.caption)

    models.clear()
    button(app, "Recheck model").click().run()
    assert any(item.value == "Model allocation (last checked): Not loaded" for item in app.caption)


def test_allocation_connection_failure_is_visible_without_blocking_asking(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            raise URLError("allocation unavailable")
        return model_ready()

    monkeypatch.setattr("urllib.request.urlopen", ollama_response)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert any(item.value == "Model allocation (last checked): Unknown" for item in app.caption)
    assert any("allocation unavailable" in item.value for item in app.text)
    assert not button(app, "Ask").disabled


@pytest.mark.parametrize("failure", ["oversized", "truncated"])
def test_invalid_allocation_response_is_reported(
    repository, tmp_path, monkeypatch, fake_embeddings, failure
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            if failure == "oversized":
                return BytesIO(b" " * (1024 * 1024 + 1))
            raise IncompleteRead(b"partial")
        return model_ready()

    monkeypatch.setattr("urllib.request.urlopen", ollama_response)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert any(item.value == "Model allocation (last checked): Unknown" for item in app.caption)
    assert any("Could not check model allocation" in item.value for item in app.text)
    assert not button(app, "Ask").disabled


def test_unset_answer_model_defaults_to_configured_name_and_matches_latest_alias(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.delenv("OLLAMA_MODEL")
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *args, **kwargs: model_list("qwen2.5-coder:latest")
    )
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert selectbox(app, "Answer model").value == "qwen2.5-coder"
    assert not button(app, "Ask").disabled


def test_answer_model_options_follow_configuration_not_installed_models(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5-coder")
    monkeypatch.setenv("OLLAMA_MODELS", "qwen2.5-coder:latest,missing-model")
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: model_list(
            "qwen2.5-coder:latest",
            "qwen2.5-coder:7b",
            "phi4:latest",
            "unconfigured-model:latest",
        ),
    )
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    answer_models = selectbox(app, "Answer model")

    assert not app.exception
    assert answer_models.options == ["qwen2.5-coder", "missing-model (unavailable)"]
    assert answer_models.value == "qwen2.5-coder"
    assert not answer_models.proto.accept_new_options
    filter_modes = answer_models.proto.DESCRIPTOR.fields_by_name[
        "filter_mode"
    ].enum_type.values_by_number
    assert filter_modes[answer_models.proto.filter_mode].name == "FILTER_MODE_NONE"
    assert not button(app, "Ask").disabled


def test_missing_configured_model_can_be_replaced_only_by_explicit_selection(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv("OLLAMA_MODEL", "missing-model")
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *args, **kwargs: model_list("other:latest")
    )
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert selectbox(app, "Answer model").value == "missing-model"
    assert any("selected answer model is unavailable" in item.value.lower() for item in app.warning)
    assert any(item.value == "missing-model" for item in app.get("code"))
    assert any(
        "startup helper" in item.value and "ollama pull MODEL" in item.value for item in app.caption
    )
    assert button(app, "Ask").disabled

    selectbox(app, "Answer model").select("other:latest").run()
    assert not app.exception
    assert not button(app, "Ask").disabled


def test_recheck_keeps_a_removed_model_selected_and_blocks_asking(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: model_list("phi4:latest", "qwen2.5-coder:latest"),
    )
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Answer model").select("qwen2.5-coder:latest").run()
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: model_list("phi4:latest"))
    button(app, "Recheck model").click().run()

    assert not app.exception
    assert selectbox(app, "Answer model").value == "qwen2.5-coder:latest"
    assert any("selected answer model is unavailable" in item.value.lower() for item in app.warning)
    assert button(app, "Ask").disabled


def test_switching_answer_model_reuses_the_existing_index(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: model_list("phi4:latest", "qwen2.5-coder:latest"),
    )
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    current_index = tmp_path / "index" / "current"
    assert current_index.is_file()

    def unexpected_rebuild(*args, **kwargs):
        raise AssertionError("Changing answer model must not rebuild the index")

    monkeypatch.setattr("repo_core.indexing.build_index", unexpected_rebuild)
    selectbox(app, "Answer model").select("qwen2.5-coder:latest").run()

    assert not app.exception
    assert current_index.is_file()


@pytest.mark.parametrize("search_method", ["Semantic", "Iterative"])
def test_submitted_model_is_used_for_generation_and_answer_attribution(
    repository, tmp_path, monkeypatch, fake_embeddings, search_method
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: model_list("phi4:latest", "qwen2.5-coder:latest"),
    )
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.indexing.search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "repo_core.indexing.hybrid_search",
        lambda _index, chunks, _embeddings, _question, **_kwargs: [chunks[0]],
    )
    requests = []
    prompts = []

    class FakeChatOllama:
        def __init__(self, *, model, **kwargs):
            requests.append((model, kwargs.get("format"), kwargs.get("num_predict")))

        def invoke(self, prompt):
            prompts.append(prompt)
            if "You are planning literal repository searches" in prompt:
                data = json.loads(prompt.split("Planning data (JSON):\n", 1)[1])
                if "sources" not in data:
                    return SimpleNamespace(
                        content=json.dumps(
                            {
                                "objective": "Answer the question",
                                "required_evidence": ["relevant excerpt"],
                                "distinctions": [],
                                "next_terms": ["telemetry"],
                            }
                        )
                    )
                return SimpleNamespace(
                    content=json.dumps(
                        {
                            "objective": "Answer the question",
                            "required_evidence": ["relevant excerpt"],
                            "distinctions": [],
                            "evidence": (
                                [{"source": 1, "supports": "Related excerpt"}]
                                if "sources" in data
                                else []
                            ),
                            "missing": [],
                            "next_terms": [] if "sources" in data else ["telemetry"],
                            "stop_reason": (
                                "sufficient_evidence" if "sources" in data else "continue"
                            ),
                        }
                    )
                )
            if "Evidence options (JSON):" in prompt:
                return SimpleNamespace(content=evaluated_response(prompt, "Answer"))
            return SimpleNamespace(content="Answer [1]")

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    monkeypatch.setattr(
        "repo_core.retrieval.answer_question",
        lambda question, sources, generate, **kwargs: generate("answer"),
    )

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Answer model").select("qwen2.5-coder:latest").run()
    selectbox(app, "Search method").select(search_method).run()
    app.text_area[0].set_value("How?")
    button(app, "Ask").click().run()

    assert not app.exception
    assert requests and all(model == "qwen2.5-coder:latest" for model, _, _ in requests)
    if search_method == "Iterative":
        assert set(requests[0][1]["properties"]) == {
            "objective",
            "required_evidence",
            "distinctions",
            "evidence",
            "missing",
            "next_terms",
            "stop_reason",
        }
        assert requests[0][1]["properties"]["stop_reason"]["enum"] == [
            "continue",
            "sufficient_evidence",
            "no_progress",
        ]
        assert requests[0][1]["properties"]["next_terms"]["items"]["maxLength"] == 80
        assert requests[0][1]["properties"]["next_terms"]["items"]["pattern"].startswith("^")
        assert requests[0][2] == 2_048
        planning_data = json.loads(prompts[0].split("Planning data (JSON):\n", 1)[1])
        assert planning_data["question"] == "How?"
        assert planning_data["sources"]
        assert "repository" in planning_data["sources"][0]
        assert sum(item.value.startswith("Iterative · Model calls:") for item in app.text) == 1
        assert any(
            item.value == "Outstanding evidence (model interpretation, last assessment): none"
            for item in app.text
        )
        assert any("model assessed the evidence as sufficient" in item.value for item in app.text)
    if search_method == "Iterative":
        assert requests[-1][1]["properties"]["claims"]["type"] == "array"
        assert requests[-1][2] == 2_048
    else:
        assert requests[-1][1] is None
        assert requests[-1][2] == 2_048
    assert any(item.value.startswith("qwen2.5-coder:latest · ") for item in app.text)
    selectbox(app, "Answer model").select("phi4").run()
    assert any(item.value.startswith("qwen2.5-coder:latest · ") for item in app.text)


@pytest.mark.parametrize("all_repositories", [False, True])
def test_iterative_ui_first_plan_assesses_candidates(
    repository, tmp_path, monkeypatch, fake_embeddings, all_repositories
):
    if all_repositories:
        configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    else:
        configure_app(monkeypatch, repository, tmp_path)
        monkeypatch.setattr("urllib.request.urlopen", model_ready)
        monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    prompts = []
    selection_prompts = []

    class FakeChatOllama:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, prompt):
            if "You are planning literal repository searches" in prompt:
                prompts.append(prompt)
                return SimpleNamespace(
                    content=json.dumps(
                        {
                            "objective": "<b>Find the component</b>",
                            "required_evidence": ["the component"],
                            "distinctions": ["input versus display"],
                            "evidence": [{"source": 1, "supports": "Relevant component"}],
                            "missing": [],
                            "next_terms": [],
                            "stop_reason": "sufficient_evidence",
                        }
                    )
                )
            if "Evidence options (JSON):" in prompt:
                selection_prompts.append(prompt)
            return SimpleNamespace(content='{"option":0}')

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    app.text_area[0].set_value("Which component?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert len(prompts) == 1
    planning_data = json.loads(prompts[0].split("Planning data (JSON):\n", 1)[1])
    assert planning_data["question"] == "Which component?"
    assert planning_data["sources"]
    assert len(selection_prompts) == 1
    assert "Question interpretation" not in selection_prompts[0]
    assert "<b>Find the component</b>" not in selection_prompts[0]
    assert 'Question (JSON string): "Which component?"' in selection_prompts[0]
    assert any(
        item.value == "Looking for (model interpretation): <b>Find the component</b>"
        for item in app.text
    )
    assert any(
        item.value == "Search targets (model interpretation): the component" for item in app.text
    )
    assert any(
        item.value == "Distinctions (model interpretation): input versus display"
        for item in app.text
    )


def test_iterative_ui_discloses_question_anchor_search(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: model_list("phi4:latest"))
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.indexing.search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "repo_core.indexing.hybrid_search",
        lambda _index, chunks, _embeddings, _question, **_kwargs: [chunks[0]],
    )

    class FakeChatOllama:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, prompt):
            if "You are planning literal repository searches" in prompt:
                return SimpleNamespace(
                    content=json.dumps(
                        {
                            "objective": "Find telemetry",
                            "required_evidence": ["<b>required</b>"],
                            "distinctions": ["origin versus display"],
                            "evidence": [],
                            "missing": ["<b>required</b>"],
                            "next_terms": [],
                            "stop_reason": "continue",
                        }
                    )
                )
            return SimpleNamespace(content='{"option":0}')

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    app.text_area[0].set_value("Where is blorbness?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert any(
        "no usable model terms; checking question anchors" in item.value for item in app.text
    )
    assert any(
        "Outstanding evidence (model interpretation, last assessment)" in item.value
        for item in app.text
    )
    assert any(
        item.value == "Search targets (model interpretation): <b>required</b>" for item in app.text
    )


def test_iterative_ui_reports_contradictory_sufficiency(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: model_list("phi4:latest"))
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.indexing.search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "repo_core.indexing.hybrid_search",
        lambda _index, chunks, _embeddings, _question, **_kwargs: [chunks[0]],
    )
    responses = iter(
        [
            {
                "objective": "Find telemetry",
                "required_evidence": ["old gap"],
                "distinctions": [],
                "evidence": [{"source": 1, "supports": "related evidence"}],
                "missing": ["origin"],
                "next_terms": [],
                "stop_reason": "sufficient_evidence",
            },
        ]
    )

    class FakeChatOllama:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, _prompt):
            return SimpleNamespace(content=json.dumps(next(responses)))

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    app.text_area[0].set_value("Where is telemetry?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert any("sufficiency requires no missing evidence" in item.value for item in app.text)
    assert any("Could not answer" in item.value for item in app.error)
    assert not any("assessed the evidence as sufficient" in item.value for item in app.caption)
    assert not any(
        item.value.startswith("Outstanding evidence (model interpretation, last assessment):")
        for item in app.text
    )
    assert any("invalid or inconsistent output" in item.value for item in app.caption)


def test_iterative_ui_replaces_resolved_model_gaps(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: model_list("phi4:latest"))
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.indexing.search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "repo_core.indexing.hybrid_search",
        lambda _index, chunks, _embeddings, _question, **_kwargs: [],
    )
    responses = iter(
        [
            {
                "objective": "Find telemetry",
                "required_evidence": ["old gap"],
                "distinctions": [],
                "evidence": [],
                "missing": ["old gap"],
                "next_terms": ["telemetry"],
                "stop_reason": "continue",
            },
            {
                "objective": "Contradictory later interpretation",
                "required_evidence": ["different goal"],
                "distinctions": ["different distinction"],
                "evidence": [],
                "missing": [],
                "next_terms": [],
                "stop_reason": "no_progress",
            },
        ]
    )
    selection_prompts = []

    class FakeChatOllama:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, prompt):
            if "You are planning literal repository searches" in prompt:
                return SimpleNamespace(content=json.dumps(next(responses)))
            selection_prompts.append(prompt)
            return SimpleNamespace(content='{"option":0}')

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    app.text_area[0].set_value("Where is telemetry?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert any(
        item.value == "Outstanding evidence (model interpretation, last assessment): none"
        for item in app.text
    )
    assert not any(
        item.value == "Outstanding evidence (model interpretation, last assessment): old gap"
        for item in app.text
    )
    assert "Question interpretation" not in selection_prompts[0]
    assert "old gap" not in selection_prompts[0]
    assert 'Question (JSON string): "Where is telemetry?"' in selection_prompts[0]


@pytest.mark.parametrize("all_repositories", [False, True])
def test_iterative_scope_limit_precedes_bootstrap_and_marks_previous_answer(
    repository, tmp_path, monkeypatch, fake_embeddings, all_repositories
):
    if all_repositories:
        configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    else:
        configure_app(monkeypatch, repository, tmp_path)
        monkeypatch.setattr("urllib.request.urlopen", model_ready)
        monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert any("Answer [1]" in item.value for item in app.get("html"))

    def unexpected_bootstrap(*_args, **_kwargs):
        pytest.fail("The scope limit must be checked before Hybrid bootstrap")

    monkeypatch.setattr("repo_core.indexing.hybrid_search", unexpected_bootstrap)
    monkeypatch.setattr("repo_core.indexing.hybrid_search_all", unexpected_bootstrap)
    monkeypatch.setattr("repo_core.retrieval.MAX_ITERATIVE_SCOPE_CHUNKS", 1)
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)
    assert not app.exception
    assert any("scope limit" in item.value for item in app.text)
    assert any("Previous answer; the latest request failed" in w.value for w in app.warning)
    monkeypatch.setattr("repo_core.retrieval.MAX_ITERATIVE_SCOPE_CHUNKS", 10_000)

    def failed_bootstrap(*_args, **_kwargs):
        raise RuntimeError("new bootstrap failure")

    monkeypatch.setattr("repo_core.indexing.hybrid_search", failed_bootstrap)
    monkeypatch.setattr("repo_core.indexing.hybrid_search_all", failed_bootstrap)
    ask(app)
    assert any("new bootstrap failure" in item.value for item in app.text)
    selectbox(app, "Search method").select("Semantic").run()
    assert any("Previous answer; the latest request failed" in w.value for w in app.warning)
    assert any("new bootstrap failure" in item.value for item in app.text)
    ask(app)
    assert not any("Previous answer; the latest request failed" in w.value for w in app.warning)


def test_iterative_deadline_after_bootstrap_prevents_planning(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    now = [0.0]
    monkeypatch.setattr("repo_core.retrieval.monotonic", lambda: now[0])

    def slow_bootstrap(_index, chunks, _embeddings, _question, **_kwargs):
        now[0] = 121.0
        return [chunks[0]]

    monkeypatch.setattr("repo_core.indexing.hybrid_search", slow_bootstrap)
    monkeypatch.setattr(
        "repo_core.retrieval.answer_question",
        lambda *_args: pytest.fail("A timed-out bootstrap must not generate an answer"),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)
    assert not app.exception
    assert any("retrieval deadline" in item.value for item in app.text)
    assert not any("Iterative planning:" in item.value for item in app.caption)


@pytest.mark.parametrize("all_repositories", [False, True])
def test_iterative_deadline_before_bootstrap_prevents_call(
    repository, tmp_path, monkeypatch, fake_embeddings, all_repositories
):
    if all_repositories:
        configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    else:
        configure_app(monkeypatch, repository, tmp_path)
        monkeypatch.setattr("urllib.request.urlopen", model_ready)
        monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    from repo_core.retrieval import IterativeSearchBudget

    now = [0.0]
    monkeypatch.setattr("repo_core.retrieval.monotonic", lambda: now[0])
    original_check_scope = IterativeSearchBudget.check_scope

    def slow_check_scope(self, sources):
        original_check_scope(self, sources)
        now[0] = 121.0

    def unexpected_bootstrap(*_args, **_kwargs):
        pytest.fail("Bootstrap must not start after the deadline")

    monkeypatch.setattr(IterativeSearchBudget, "check_scope", slow_check_scope)
    monkeypatch.setattr("repo_core.indexing.hybrid_search", unexpected_bootstrap)
    monkeypatch.setattr("repo_core.indexing.hybrid_search_all", unexpected_bootstrap)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search method").select("Iterative").run()
    ask(app)
    assert not app.exception
    assert any("retrieval deadline" in item.value for item in app.text)


def test_previous_answer_is_marked_after_non_iterative_failure(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)

    def failed(*_args, **_kwargs):
        raise RuntimeError("semantic failure")

    monkeypatch.setattr("repo_core.indexing.search", failed)
    ask(app)
    app.run()
    assert any("Previous answer; the latest request failed" in w.value for w in app.warning)
    assert any("semantic failure" in item.value for item in app.text)
    button(app, "Clear answer").click().run()
    assert not any("Failed request scope:" in item.value for item in app.caption)
    assert not any("Failed request timing:" in item.value for item in app.caption)


def test_first_failed_search_remains_visible_after_rerun(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    def failed(*_args, **_kwargs):
        raise RuntimeError("first search failure")

    monkeypatch.setattr("repo_core.indexing.search", failed)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert sum("Could not answer" in item.value for item in app.error) == 1
    app.run()
    assert sum("Could not answer" in item.value for item in app.error) == 1
    assert any("first search failure" in item.value for item in app.text)
    assert any("Retrieval:" in item.value for item in app.caption)


def test_failed_search_scope_and_timing_remain_identified_after_scope_change(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings)

    def failed(*_args, **_kwargs):
        raise RuntimeError("scope failure")

    monkeypatch.setattr("repo_core.indexing.search", failed)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.selectbox[0].select("alpha").run()
    ask(app)
    app.selectbox[0].select("beta").run()
    assert any("Failed request scope: alpha" in item.value for item in app.caption)
    assert any("Failed request timing:" in item.value for item in app.caption)
    assert any("scope failure" in item.value for item in app.text)


def test_stale_index_replaces_previous_failure_reason(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("repo_core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    app.session_state["last_search_failure"] = "older failure"
    (repository / "README.md").write_text("Changed content", encoding="utf-8")
    ask(app)
    assert any("Previous answer; the latest request failed" in w.value for w in app.warning)
    assert any("index was out of date" in item.value for item in app.text)
    assert not any("older failure" in item.value for item in app.text)
    button(app, "Build / refresh index").click().run()
    assert any("index was out of date" in item.value for item in app.text)
    assert any("Refresh any stale index" in item.value for item in app.text)


def test_empty_installed_model_list_disables_asking(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: model_list())
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert any("No Ollama models are installed" in item.value for item in app.warning)
    assert any(item.value == "phi4" for item in app.get("code"))
    assert any(
        "startup helper" in item.value and "ollama pull MODEL" in item.value for item in app.caption
    )
    assert button(app, "Ask").disabled


def test_answer_model_selection_is_session_local(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *args, **kwargs: model_list("phi4:latest", "qwen2.5-coder:latest"),
    )
    monkeypatch.setattr("repo_core.indexing.create_embeddings", lambda _: fake_embeddings)

    first = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    second = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(first, "Answer model").select("qwen2.5-coder:latest").run()

    assert not first.exception and not second.exception
    assert selectbox(first, "Answer model").value == "qwen2.5-coder:latest"
    assert selectbox(second, "Answer model").value == "phi4"


def test_app_pins_generation_during_size_and_load(tmp_path, monkeypatch, fake_embeddings):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    from repo_core.indexing import index_generation, index_storage_size, load_index

    switched = []
    loaded = []

    def switch_after_size(directory, generation=None):
        size = index_storage_size(directory, generation)
        if not switched:
            repo = repositories[0]
            build_index(
                scan_repository(repo.path),
                repo.path,
                directory,
                MODEL,
                fake_embeddings,
                reuse_embeddings=False,
                repository_identity=repo.identity,
            )
            assert index_generation(directory) != generation
            switched.append(generation)
        return size

    def track_load(directory, root, model, generation=None, repository_identity=None):
        loaded.append(generation)
        return load_index(directory, root, model, generation, repository_identity)

    monkeypatch.setattr("repo_core.indexing.index_storage_size", switch_after_size)
    monkeypatch.setattr("repo_core.indexing.load_index", track_load)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert switched[0] == loaded[0]
