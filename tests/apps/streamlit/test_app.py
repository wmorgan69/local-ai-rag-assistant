import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from html.parser import HTMLParser
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
from threading import Event
from time import monotonic, perf_counter, sleep
from types import SimpleNamespace
from urllib.error import URLError

import httpx
import pytest
import requests
import streamlit as st
from markdown_it import MarkdownIt
from rag_repo.core.agent_harness import AgentResult
from rag_repo.core.indexing import build_index, index_directory
from rag_repo.core.repository import discover_repositories
from rag_repo.core.retrieval import NO_CITATION_WARNING
from rag_repo.core.scanner import index_is_current, scan_repository
from rag_ui import chat_history
from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parents[3] / "apps" / "streamlit" / "src" / "rag_ui" / "app.py"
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


def inspect_markdown(value):
    class MarkdownOutput(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.tags = []
            self.text = []

        def handle_starttag(self, tag, _attrs):
            self.tags.append(tag)

        def handle_data(self, data):
            self.text.append(data)

    output = MarkdownOutput()
    output.feed(MarkdownIt().render(value))
    return output


@pytest.fixture(autouse=True)
def answer_test_harness(monkeypatch):
    """Route Streamlit tests through an authenticated in-process RAG API."""
    import urllib.request

    import rag_repo.api.answer_worker as worker
    import rag_repo.api.services as api_services
    import rag_repo.core.cpu_tuning as cpu_tuning
    import rag_repo.core.indexing as indexing
    import rag_repo.core.retrieval as retrieval
    import rag_repo.core.scanner as scanner
    import rag_repo.core.services as core_services
    from fastapi.testclient import TestClient
    from rag_repo.api.ollama_transport import generate
    from rag_repo.api.server import create_app
    from rag_repo.api.services import RAGServices
    from rag_ui.api_client import RAGAPIClient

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

    for module, names in (
        (
            indexing,
            (
                "build_index",
                "create_embeddings",
                "index_directory",
                "index_generation",
            ),
        ),
        (scanner, ("index_is_current", "scan_repository")),
        (
            core_services,
            ("load_repository_snapshot", "repository_scope"),
        ),
        (cpu_tuning, ("cpu_tuning_session",)),
    ):
        for name in names:
            monkeypatch.setattr(api_services, name, forward(module, name))

    class DynamicBuildLock:
        def __enter__(self):
            self.lock = indexing.INDEX_BUILD_LOCK
            return self.lock.__enter__()

        def __exit__(self, exc_type, exc_value, traceback):
            return self.lock.__exit__(exc_type, exc_value, traceback)

    monkeypatch.setattr(api_services, "INDEX_BUILD_LOCK", DynamicBuildLock())
    monkeypatch.setattr(
        api_services,
        "urlopen",
        lambda *args, **kwargs: urllib.request.urlopen(*args, **kwargs),
    )
    monkeypatch.setattr(
        api_services,
        "run_answer",
        lambda *args, **kwargs: worker.answer(*args, **kwargs),
    )
    monkeypatch.setattr(
        "requests.post",
        lambda *args, **kwargs: model_load_response({"done": True, "done_reason": "load"}),
    )
    monkeypatch.setattr(
        api_services,
        "index_is_current",
        lambda root, metadata: scanner.index_is_current(root, metadata),
    )

    in_process_apps = []
    clients = []

    class InProcessRAGAPIClient(RAGAPIClient):
        def __init__(self, base_url, *, token=None, token_file=None, timeout=10.0):
            super().__init__(base_url, token=token, token_file=token_file, timeout=timeout)
            if not in_process_apps:
                service = RAGServices(
                    repository_root=Path(os.environ["REPOSITORY_ROOT"]),
                    index_dir=Path(os.environ["INDEX_DIR"]),
                    embedding_model=os.environ.get("EMBEDDING_MODEL", MODEL),
                    ollama_url=os.environ.get("OLLAMA_URL", "http://ollama:11434"),
                    ollama_model=os.environ.get("OLLAMA_MODEL") or "mimo-v2.6:9b-q4_K_M",
                    ollama_models=os.environ.get("OLLAMA_MODELS", ""),
                    repository_label=os.environ.get("REPOSITORY_LABEL", ""),
                    single_url=os.environ.get("REPOSITORY_URL", ""),
                    urls=os.environ.get("REPOSITORY_URLS", ""),
                )
                in_process_apps.append(create_app(service, client_tokens={self.token}))
            self.test_app = in_process_apps[0]
            self._http.close()
            self._http = TestClient(self.test_app, base_url="http://api:8000")
            clients.append(self)

        def _stream_request(self, *args, **kwargs):
            api_services.MAX_SCOPE_INDEX_BYTES = indexing.MAX_SCOPE_INDEX_BYTES
            api_services.MAX_QUESTION_CHARS = retrieval.MAX_QUESTION_CHARS
            return super()._stream_request(*args, **kwargs)

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", InProcessRAGAPIClient)

    class MetadataStream(httpx.AsyncByteStream):
        def __init__(self, metadata):
            self.metadata = metadata

        async def __aiter__(self):
            yield json.dumps(self.metadata).encode()

    def stubbed_generate(prompt, model, base_url, cancellation, timeout_seconds, **mode):
        def respond(request):
            payload = json.loads(request.content)
            if request.url.path == "/api/show":
                if model in ("qwen3:8b", "mimo-v2.6:9b", "mimo-v2.6:9b-q4_K_M"):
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
        client = app.session_state.get("rag_api_client")
        if client is None or not hasattr(client, "test_app"):
            return result

        job_ids = []
        answer_job = app.session_state.get("answer_job")
        if answer_job and answer_job.get("api"):
            record = client.test_app.state.jobs._jobs.get(answer_job["job_id"])
            heartbeat = record.heartbeat_worker if record is not None else None
            worker_instance = getattr(heartbeat, "__self__", None)
            if worker_instance is not None:
                answer_job["worker"] = worker_instance
            if not getattr(app, "_manual_answer", False):
                job_ids.append(answer_job["job_id"])
        for state in app.session_state.get("repository_index_states", {}).values():
            job_id = state.get("api_index_job")
            if job_id and not getattr(app, "_manual_index_build", False):
                job_ids.append(job_id)
        model_job_id = app.session_state.get("model_load_job_id")
        if model_job_id and not getattr(app, "_manual_model_load", False):
            job_ids.append(model_job_id)

        waited = False
        for job_id in job_ids:
            deadline = monotonic() + 10
            while monotonic() < deadline:
                status = client.job(job_id)
                if status["state"] not in {"running", "cancelling"}:
                    waited = True
                    break
                sleep(0.01)
            else:
                raise AssertionError(f"API job {job_id} did not finish")
        if waited:
            result = original_run(app)

        answer_job = app.session_state.get("answer_job")
        if answer_job and answer_job.get("api") and "worker" not in answer_job:
            record = client.test_app.state.jobs._jobs.get(answer_job["job_id"])
            heartbeat = record.heartbeat_worker if record is not None else None
            worker_instance = getattr(heartbeat, "__self__", None)
            if worker_instance is not None:
                answer_job["worker"] = worker_instance
        return result

    monkeypatch.setattr(AppTest, "_run", run_and_wait)
    yield original_run
    for client in clients:
        client.test_app.state.jobs.cancel_all()
        for record in client.test_app.state.jobs._jobs.values():
            heartbeat = record.heartbeat_worker
            worker_instance = getattr(heartbeat, "__self__", None)
            if worker_instance is not None:
                worker_instance._done.wait(2)
        client.close()


@pytest.fixture(autouse=True)
def clear_resource_cache():
    st.cache_resource.clear()
    st.cache_data.clear()
    yield
    st.cache_resource.clear()
    st.cache_data.clear()


def configure_app(monkeypatch, repository, tmp_path):
    monkeypatch.setenv("RAG_API_URL", "http://api:8000")
    monkeypatch.setenv("RAG_API_CLIENT_TOKEN", "test-token")
    monkeypatch.delenv("RAG_API_TOKEN_FILE", raising=False)
    monkeypatch.delenv("REPOSITORY_URL", raising=False)
    monkeypatch.delenv("REPOSITORY_URLS", raising=False)
    monkeypatch.setenv("REPOSITORY_ROOT", str(repository))
    monkeypatch.setenv("REPOSITORY_LABEL", r"C:\repos\light-controller-simulator")
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "index"))
    configure_chat_history_path(monkeypatch, tmp_path)
    monkeypatch.setenv("EMBEDDING_MODEL", MODEL)
    monkeypatch.setenv("OLLAMA_MODEL", "phi4")
    monkeypatch.setenv(
        "OLLAMA_MODELS",
        "other:latest,qwen2.5-coder:latest,qwen2.5-coder:7b,qwen3:8b,ministral-3:8b",
    )
    monkeypatch.setenv("EMBEDDING_REUSE", "1")
    monkeypatch.setenv("EMBEDDING_CPU_TUNE", "0")


def test_missing_api_url_stops_instead_of_direct_fallback(monkeypatch, repository, tmp_path):
    monkeypatch.delenv("RAG_API_URL", raising=False)
    monkeypatch.delenv("RAG_API_CLIENT_TOKEN", raising=False)
    monkeypatch.delenv("RAG_API_TOKEN_FILE", raising=False)
    monkeypatch.setenv("REPOSITORY_ROOT", str(repository))
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "index"))

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert any("RAG_API_URL is required" in item.value for item in app.error)
    assert "rag_api_client" not in app.session_state
    assert not app.text_area


def model_ready(url=None, *args, **kwargs):
    if url is not None and str(url).endswith("/api/ps"):
        return BytesIO(b'{"models": []}')
    return BytesIO(b'{"models": [{"name": "phi4:latest"}]}')


def configure_chat_history_path(monkeypatch, tmp_path):
    monkeypatch.delenv("RAG_CHAT_HISTORY_PATH", raising=False)
    if os.name == "nt":
        monkeypatch.setattr(
            chat_history,
            "_windows_local_app_data",
            lambda: tmp_path / "local-app-data",
        )
    else:
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))


def button(app, label):
    return next(item for item in app.button if item.label == label)


def start_new_chat(app):
    if button(app, "New chat").disabled:
        next(
            item for item in app.checkbox if item.label == "Confirm discarding unsaved chat changes"
        ).check().run()
    button(app, "New chat").click().run()


def selectbox(app, label):
    return next(item for item in app.selectbox if item.label == label)


def fake_iterative_search(_question, candidates, *_args, **kwargs):
    kwargs["intent_progress"]("Find evidence", ["direct evidence"], [])
    return candidates[:1]


def model_list(*names):
    return BytesIO(
        json.dumps(
            {"models": [{"name": name, "size": 1, "size_vram": 0} for name in names]}
        ).encode()
    )


def model_load_response(payload):
    content = json.dumps(payload).encode("utf-8")
    raw = SimpleNamespace(closed=False, read=lambda _size: content)

    def close():
        raw.closed = True

    return SimpleNamespace(
        raw=raw,
        headers={},
        raise_for_status=lambda: None,
        close=close,
    )


def test_app_starts_with_moved_entrypoint(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def unavailable(*args, **kwargs):
        raise URLError("model unavailable")

    monkeypatch.setattr("urllib.request.urlopen", unavailable)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert app.title[0].value == "Chat"
    assert not any("Ask your repository" in item.value for item in app.title)
    assert not any("Iterative evaluates multiple sources" in item.value for item in app.caption)
    assert any("Could not retrieve installed models" in item.value for item in app.warning)
    assert any("model unavailable" in item.value for item in app.text)
    assert any(
        "stMainBlockContainer" in item.value and "max-width: none" in item.value
        for item in app.markdown
    )
    assert selectbox(app, "Repository").value == "light-controller-simulator"
    assert selectbox(app, "Repository").disabled
    assert (tmp_path / "index" / "current").is_file()
    assert any("Index ready" in item.value for item in app.markdown)
    assert button(app, "Ask").disabled


def test_missing_index_is_built_on_startup_with_progress(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert (tmp_path / "index" / "current").is_file()
    assert any("Index ready" in item.value for item in app.markdown)
    assert not button(app, "Ask").disabled


def test_agent_mode_answers_without_repositories_or_an_index(tmp_path, monkeypatch):
    configure_app(monkeypatch, tmp_path / "empty-repository-root", tmp_path)
    (tmp_path / "empty-repository-root").mkdir()
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    calls = []

    class FakeChatOllama:
        def __init__(self, **kwargs):
            calls.append({"options": kwargs, "prompts": []})

        def invoke(self, prompt):
            calls[-1]["prompts"].append(prompt)
            if len(calls) == 1:
                return SimpleNamespace(
                    content=json.dumps(
                        {
                            "action": "show_code",
                            "language": "html",
                            "content": "<h1>Hello, world!</h1> [1]",
                        }
                    )
                )
            return SimpleNamespace(content='{"action":"finish","answer":"Example."}')

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    monkeypatch.setattr(
        "rag_repo.core.indexing.create_embeddings",
        lambda *_args, **_kwargs: pytest.fail("Agent mode must not build an index."),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception

    selectbox(app, "Search & answer mode").select("Agent").run()
    app.text_area[0].set_value("Show me hello world in HTML")
    button(app, "Ask").click().run()

    assert not app.exception
    assert len(calls) == 2
    assert len(calls[0]["prompts"]) == 1
    assert "Show me hello world in HTML" in calls[0]["prompts"][0]
    assert "no repository" in calls[0]["prompts"][0].casefold()
    assert "AGENT_DECISION_SCHEMA" not in calls[0]["prompts"][0]
    assert app.session_state["last_answer"][1] == "Agent"
    assert app.session_state["last_answer"][2] == "phi4"
    assert app.session_state["last_answer"][5] == []
    assert any(
        "Model-generated" in item.value and "not repository-grounded" in item.value
        for item in app.caption
    )
    assert not any("The model did not cite a source" in item.value for item in app.warning)
    rendered_answer = "\n".join(item.value for item in app.get("html"))
    assert "<p>Example.</p>" in rendered_answer
    assert any("<h1>Hello, world!</h1> [1]" in item.value for item in app.code)
    assert "<h1>" not in rendered_answer
    assert "Example [1]" not in rendered_answer
    assert any("Agent scope: No repository" in item.value for item in app.text)
    assert any(item.value == "Agent activity" for item in app.subheader)
    assert {item.label for item in app.expander} >= {
        "1. Show code — displayed",
        "2. Finish — answered",
    }
    assert any("Stop reason: answered" in item.value for item in app.caption)
    assert any(
        "Completed" in item.value
        and "Model decisions: 2 of 5" in item.value
        and "Tool steps: 1 of 4" in item.value
        for item in app.caption
    )


def test_agent_repository_context_is_opt_in_single_and_uses_repository_id(
    tmp_path, monkeypatch, fake_embeddings
):
    from rag_ui.api_client import APIClientError, RAGAPIClient

    configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()

    context = selectbox(app, "Repository")
    assert context.value == ("none",)
    repositories = app.session_state["last_repository_status"]["repositories"]
    assert context.options == [
        "Agent scope: No repository",
        "All repositories",
        *[f"Repository · {item['label']} · [id: {item['id']}]" for item in repositories],
    ]
    assert not button(app, "Ask").disabled

    repository_id = next(
        item["id"]
        for item in app.session_state["last_repository_status"]["repositories"]
        if item["label"] == "alpha"
    )
    context.select(("repository", repository_id)).run()
    assert not button(app, "Ask").disabled

    previous_answer = (
        "Agent (no repository)",
        "Agent",
        "phi4",
        "Earlier question",
        "Earlier answer.",
        [],
    )
    app.session_state["last_answer"] = previous_answer
    app.run()
    assert any("Unknown repository scope" in item.value for item in app.text)
    assert any("Earlier question" in item.value for item in app.text)
    assert any("Earlier answer." in item.value for item in app.get("html"))
    requests = []

    def reject_start(_self, **request):
        requests.append(request)
        raise APIClientError("The request body or parameters are invalid.", code="invalid_input")

    monkeypatch.setattr(RAGAPIClient, "start_answer", reject_start)
    app.text_area[0].set_value("Ask with selected repository context.")
    button(app, "Ask").click().run()

    assert not app.exception
    assert requests[0]["repository_scope"] == repository_id
    assert requests[0]["method"] == "Agent"
    assert app.session_state["last_answer"] == previous_answer
    assert any(
        f"Failed request scope: Repository · alpha · [id: {repository_id}]"
        in "".join(inspect_markdown(item.value).text)
        for item in app.caption
    )


def test_agent_all_repositories_uses_rag_and_retains_display_evidence(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    decisions = iter(
        [
            '{"action":"search","query":"MQTT controller"}',
            '{"action":"show_code","language":"text","content":"Example","evidence_ids":["S1"]}',
            '{"action":"finish","evidence":["S1","S2"]}',
        ]
    )

    def generate(_worker, _prompt, _model, _url, _timeout, **mode):
        return (
            next(decisions) if mode.get("agent_decision") else "Controllers in both repos. [1] [2]"
        )

    monkeypatch.setattr("rag_repo.api.answer_worker.AnswerWorker.generate", generate)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    selectbox(app, "Repository").select(("all",)).run()
    assert not button(app, "Ask").disabled
    assert button(app, "Where is configuration loaded?")
    assert not any(item.label == "Show me HTML code for Hello World." for item in app.button)
    ask(app)
    assert not app.exception
    assert app.session_state["last_answer_scope_key"][0] == "all"
    assert {source.repository for source in app.session_state["last_answer"][5]} == {
        "alpha",
        "beta",
    }
    assert any("Agent · All repositories" in item.value for item in app.text)
    assert any(item.value == "Example" for item in app.code)
    assert sum(item.value == "Agent activity" for item in app.subheader) == 1


def test_agent_all_repositories_requires_explicit_index_builds(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=False)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("all",)).run()
    assert not app.exception
    assert button(app, "Ask").disabled
    assert sum(item.label == "Build index" for item in app.button) == 2
    assert not any(
        state.get("api_index_job")
        for state in app.session_state["repository_index_states"].values()
    )
    assert not any("selected Agent repository is unavailable" in item.value for item in app.error)


def test_chat_retains_turns_and_captured_metadata_without_implicit_history(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    requests = []

    class ChatClient(FakeAPIClient):
        def start_answer(self, **payload):
            requests.append(payload)
            return super().start_answer(**payload)

        def job(self, job_id):
            result = super().job(job_id)
            if result.get("result"):
                result["result"]["answer"] = f"Answer for {requests[-1]['question']}"
            return result

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ChatClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("First question")
    button(app, "Ask").click().run()
    selectbox(app, "Search & answer mode").select("Keyword").run()
    app.text_area[0].set_value("Second question")
    button(app, "Ask").click().run()
    assert not app.exception
    turns = app.session_state["chat_history"]
    assert [turn["question"] for turn in turns] == ["First question", "Second question"]
    assert [turn["method"] for turn in turns] == ["Semantic", "Keyword"]
    assert len(app.get("chat_message")) == 4
    assert all(
        f"Answer for {question}" in "\n".join(item.value for item in app.get("html"))
        for question in ("First question", "Second question")
    )
    assert any("Model output and citations are unverified" in item.value for item in app.caption)
    assert any("Open the top-left sidebar" in item.value for item in app.caption)
    assert requests[-1] == {
        "question": "Second question",
        "repository_scope": "a" * 64,
        "model": "phi4",
        "method": "Keyword",
    }
    start_new_chat(app)
    assert not app.exception
    assert app.session_state["chat_history"] == []
    assert "last_answer" not in app.session_state
    assert selectbox(app, "Search & answer mode").value == "Keyword"
    assert app.text_area[0].value == ""


def test_saved_chat_restores_across_sessions_without_sending_previous_turns(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    requests = []

    class ChatClient(FakeAPIClient):
        def start_answer(self, **payload):
            requests.append(payload)
            return super().start_answer(**payload)

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ChatClient)
    first_session = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    first_session.text_area[0].set_value("Saved question")
    button(first_session, "Ask").click().run()
    button(first_session, "Save chat").click().run()
    assert not first_session.exception
    assert any("Chat saved locally" in item.value for item in first_session.info)

    second_session = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    saved_chats = selectbox(second_session, "Saved conversations")
    assert len(saved_chats.options) == 1
    saved_chats.select(saved_chats.options[0]).run()
    button(second_session, "Open chat").click().run()

    assert not second_session.exception
    assert [turn["question"] for turn in second_session.session_state["chat_history"]] == [
        "Saved question"
    ]
    assert any("Saved question" in item.value for item in second_session.text)
    assert any("were not sent to the model" in item.value for item in second_session.info)
    assert len(requests) == 1

    second_session.text_area[0].set_value("Follow-up question")
    button(second_session, "Ask").click().run()
    saved = chat_history.load_conversation(second_session.session_state["saved_chat_id"])
    assert [turn["question"] for turn in saved["turns"]] == [
        "Saved question",
        "Follow-up question",
    ]
    assert requests[-1]["question"] == "Follow-up question"
    assert "conversation" not in requests[-1]

    button(second_session, "Delete chat").click().run()
    assert not second_session.exception
    assert [turn["question"] for turn in second_session.session_state["chat_history"]] == [
        "Saved question",
        "Follow-up question",
    ]
    assert not chat_history.list_conversations()


def test_stale_saved_chat_keeps_new_turns_in_memory_and_saves_as_a_copy(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    button(app, "Save chat").click().run()

    conversation_id = app.session_state["saved_chat_id"]
    saved_revision = app.session_state["saved_chat_revision"]
    chat_history.update_conversation(
        conversation_id,
        "Changed elsewhere",
        app.session_state["chat_history"],
        expected_revision=saved_revision,
    )
    app.text_area[0].set_value("Follow-up question")
    button(app, "Ask").click().run()

    assert not app.exception
    assert [turn["question"] for turn in app.session_state["chat_history"]] == [
        "How does the MQTT controller work?",
        "Follow-up question",
    ]
    assert "saved_chat_id" not in app.session_state
    assert any("use Save chat to keep it as a separate copy" in item.value for item in app.error)
    assert chat_history.load_conversation(conversation_id)["title"] == "Changed elsewhere"

    button(app, "Save chat").click().run()
    assert len(chat_history.list_conversations()) == 2
    assert not app.exception


def test_clearing_saved_chats_requires_confirmation(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    button(app, "Save chat").click().run()

    assert button(app, "Clear saved history").disabled
    next(item for item in app.checkbox if item.label == "Confirm clearing all saved chats").check()
    app.run()
    assert not button(app, "Clear saved history").disabled
    button(app, "Clear saved history").click().run()

    assert not app.exception
    assert chat_history.list_conversations() == []
    assert app.session_state["chat_history"]


def test_new_chat_requires_confirmation_after_local_save_failure(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)

    def fail_save(*_args, **_kwargs):
        raise chat_history.ChatHistoryError("The local store is unavailable.")

    monkeypatch.setattr(chat_history, "save_conversation", fail_save)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    button(app, "Save chat").click().run()

    assert button(app, "New chat").disabled
    assert any("The local store is unavailable" in item.value for item in app.error)
    next(
        item for item in app.checkbox if item.label == "Confirm discarding unsaved chat changes"
    ).check()
    app.run()
    button(app, "New chat").click().run()

    assert not app.exception
    assert app.session_state["chat_history"] == []


def test_new_chat_requires_confirmation_for_session_only_transcript(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)

    assert "saved_chat_id" not in app.session_state
    assert button(app, "New chat").disabled
    next(
        item for item in app.checkbox if item.label == "Confirm discarding unsaved chat changes"
    ).check()
    app.run()
    button(app, "New chat").click().run()

    assert not app.exception
    assert app.session_state["chat_history"] == []


def test_open_saved_chat_requires_confirmation_for_session_only_transcript(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    saved_question = app.session_state["chat_history"][0]["question"]
    button(app, "Save chat").click().run()
    button(app, "New chat").click().run()
    app.text_area[0].set_value("Unsaved question")
    button(app, "Ask").click().run()

    assert not app.exception
    assert button(app, "Open chat").disabled
    next(
        item for item in app.checkbox if item.label == "Confirm discarding unsaved chat changes"
    ).check()
    app.run()
    button(app, "Open chat").click().run()

    assert not app.exception
    assert [turn["question"] for turn in app.session_state["chat_history"]] == [saved_question]


@pytest.mark.parametrize("action", ["New chat", "Open chat"])
def test_legacy_last_answer_requires_confirmation_before_replacement(monkeypatch, tmp_path, action):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)

    saved_question = app.session_state["chat_history"][0]["question"]
    if action == "Open chat":
        button(app, "Save chat").click().run()
        current_chat_id = app.session_state["saved_chat_id"]
    else:
        current_chat_id = "stale-saved-chat"
    legacy_answer = app.session_state["last_answer"]
    app.session_state["chat_history"] = []
    app.session_state["saved_chat_id"] = current_chat_id
    app.run()

    assert not app.exception
    assert button(app, action).disabled
    assert app.session_state["last_answer"] == legacy_answer
    assert app.session_state["saved_chat_id"] == current_chat_id
    next(
        item for item in app.checkbox if item.label == "Confirm discarding unsaved chat changes"
    ).check()
    app.run()
    button(app, action).click().run()

    assert not app.exception
    if action == "New chat":
        assert "last_answer" not in app.session_state
    else:
        assert "last_answer" not in app.session_state
        assert [turn["question"] for turn in app.session_state["chat_history"]] == [saved_question]


def test_legacy_last_answer_can_be_saved_without_overwriting_saved_chat(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    button(app, "Save chat").click().run()

    original_chat_id = app.session_state["saved_chat_id"]
    legacy_answer = app.session_state["last_answer"]
    app.session_state["chat_history"] = []
    app.run()

    assert not app.exception
    assert app.session_state["saved_chat_id"] == original_chat_id
    assert not button(app, "Save chat").disabled
    button(app, "Save chat").click().run()

    saved_ids = {item["id"] for item in chat_history.list_conversations()}
    assert original_chat_id in saved_ids
    assert app.session_state["saved_chat_id"] in saved_ids
    assert app.session_state["saved_chat_id"] != original_chat_id
    restored = chat_history.load_conversation(app.session_state["saved_chat_id"])
    assert restored["turns"][0]["display"]["last_answer"][4] == legacy_answer[4]


def test_unreadable_chat_store_can_be_removed_after_confirmation(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    database = chat_history.default_history_path()
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    database.write_bytes(b"not a SQLite database")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert any("Could not read local chat history" in item.value for item in app.error)
    assert button(app, "Remove unreadable history file").disabled
    next(
        item
        for item in app.checkbox
        if item.label == "Confirm removing the unreadable history file"
    ).check()
    app.run()
    button(app, "Remove unreadable history file").click().run()

    assert not app.exception
    assert not database.exists()
    assert chat_history.list_conversations() == []


def test_chat_failed_turn_keeps_previous_answer_and_disables_clear_during_answer(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)

    class ChatClient(FakeAPIClient):
        pass

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ChatClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    ChatClient.answer_state = "failure"
    app.text_area[0].set_value("Failed question")
    button(app, "Ask").click().run()
    assert not app.exception
    assert [turn["outcome"] for turn in app.session_state["chat_history"]] == ["answered", "failed"]
    assert any("It uses MQTT" in item.value for item in app.get("html"))
    assert any("Deterministic answer failure." in item.value for item in app.text)
    ChatClient.answer_state = "running"
    app._manual_answer = True
    app.text_area[0].set_value("Running question")
    button(app, "Ask").click().run()
    assert button(app, "New chat").disabled
    button(app, "Stop").click().run()


def test_composer_model_selection_applies_to_next_turn(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    requests = []

    class ChatClient(FakeAPIClient):
        def models(self):
            status = super().models()
            status["configured"].append("other")
            status["installed"].append("other")
            return status

        def start_answer(self, **payload):
            requests.append(payload)
            return super().start_answer(**payload)

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ChatClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert all(item.label != "Answer model" for item in app.sidebar.selectbox)
    ask(app)
    selectbox(app, "Answer model").select("other").run()
    app.text_area[0].set_value("Next question")
    button(app, "Ask").click().run()
    assert not app.exception
    assert [request["model"] for request in requests] == ["phi4", "other"]
    assert [turn["model"] for turn in app.session_state["chat_history"]] == ["phi4", "other"]


def test_chat_retention_is_bounded_and_reports_removed_turns(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    for number in range(21):
        app.text_area[0].set_value(f"Question {number}")
        button(app, "Ask").click().run()
    assert not app.exception
    history = app.session_state["chat_history"]
    assert len(history) == 20
    assert history[0]["question"] == "Question 1"
    assert history[-1]["question"] == "Question 20"
    assert any("1 earlier turns were removed" in item.value for item in app.caption)


def test_chat_new_chat_is_disabled_during_index_operation(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class IndexClient(FakeAPIClient):
        def index_build_active(self):
            return True

        def index_build_status(self):
            return {"index_build_active": True, "progress": None}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", IndexClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert button(app, "New chat").disabled


def test_chat_removed_success_is_not_resurrected_after_failed_turns(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class ChatClient(FakeAPIClient):
        pass

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ChatClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    ChatClient.answer_state = "failure"
    for number in range(20):
        app.text_area[0].set_value(f"Failure {number}")
        button(app, "Ask").click().run()
    assert not app.exception
    assert len(app.session_state["chat_history"]) == 20
    assert len(app.get("chat_message")) == 40
    assert not any("It uses MQTT" in item.value for item in app.get("html"))
    assert not any("completed request timing:" in item.value.lower() for item in app.caption)


def test_chat_history_budget_accounts_for_cached_active_previews(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.session_state["agent_mermaid_cache"] = {"active": b"x" * (32 * 1024 * 1024)}
    app.session_state["chat_history"] = [
        {
            "id": 1,
            "question": "Diagram",
            "method": "Agent",
            "model": "phi4",
            "scope": "Agent scope: No repository",
            "scope_key": ("none",),
            "outcome": "answered",
            "timings": {},
            "display": {
                "last_answer": (
                    "Agent scope: No repository",
                    "Agent",
                    "phi4",
                    "Diagram",
                    "```mermaid\nflowchart LR\nA --> B\n```",
                    [],
                ),
                "last_answer_scope_key": ("none",),
            },
        }
    ]
    app.run()
    assert not app.exception
    assert app.session_state["chat_history"][0]["preview_cache"] == {}
    assert any("preview memory limit reached" in item.value for item in app.caption)


def test_chat_stop_then_scope_change_discards_partial_output(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class Client(FakeAPIClient):
        stopped = False
        complete = False

        def cancel_job(self, job_id):
            type(self).stopped = True
            return {"id": job_id, "state": "cancelling"}

        def job(self, job_id):
            return {
                "id": job_id,
                "operation": "answer",
                "state": "cancelled"
                if type(self).complete
                else "cancelling"
                if type(self).stopped
                else "running",
                "progress": {
                    "details": {
                        "activity": [
                            {
                                "sequence": 1,
                                "action": "Show code",
                                "status": "displayed",
                                "request": {},
                                "result": {
                                    "language": "text",
                                    "content": "Invalidated output",
                                },
                            }
                        ],
                    },
                },
            }

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", Client)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    app._manual_answer = True
    ask(app)
    button(app, "Stop").click().run()
    assert app.session_state["answer_job"]["stop_requested"]
    selectbox(app, "Repository").select(("none",)).run()
    assert not any("Invalidated output" in item.value for item in app.code)
    Client.complete = True
    app.run()
    assert not app.exception
    turn = app.session_state["chat_history"][0]
    assert turn["discarded"]
    assert turn["details"] == {}
    assert not any("Invalidated output" in item.value for item in app.code)


def test_agent_repository_context_requires_explicit_index_build(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_ui.api_client import APIClientError

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    client = app.session_state["rag_api_client"]
    repository_status = client.repositories()
    repository_status["repositories"][0]["index"]["state"] = "missing"
    monkeypatch.setattr(client, "repositories", lambda: repository_status)

    context = selectbox(app, "Repository")
    context.select(("repository", repository_status["repositories"][0]["id"])).run()

    assert not app.exception
    assert button(app, "Ask").disabled
    assert not button(app, "Build / refresh index").disabled
    assert any("Index not built" in item.value for item in app.info)
    assert (
        app.session_state["repository_index_states"][
            repository_status["repositories"][0]["id"]
        ].get("api_index_job")
        is None
    )

    def unavailable_status():
        raise APIClientError("Repository status unavailable.", code="unavailable")

    monkeypatch.setattr(client, "repositories", unavailable_status)
    app.run()

    assert not app.exception
    assert selectbox(app, "Repository").value == (
        "repository",
        repository_status["repositories"][0]["id"],
    )
    assert button(app, "Ask").disabled
    assert any("Repository status unavailable" in item.value for item in app.warning)


def test_completed_scoped_general_answer_displays_its_captured_sources(
    tmp_path, monkeypatch, fake_embeddings
):
    from types import SimpleNamespace

    configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    repository = next(
        item
        for item in app.session_state["last_repository_status"]["repositories"]
        if item["label"] == "alpha"
    )
    source = SimpleNamespace(
        repository="alpha",
        identity=repository["id"],
        chunk=SimpleNamespace(
            path="README.md",
            start_line=1,
            end_line=2,
            text="alpha MQTT controller",
        ),
    )
    app.session_state["last_answer"] = (
        "alpha",
        "Agent",
        "phi4",
        "How does alpha work?",
        "Scoped answer [1]",
        [source],
    )
    app.session_state["last_answer_generations"] = [
        (repository["id"], repository["index"]["generation"])
    ]
    app.run()

    assert not app.exception
    assert any("phi4 · Agent · Unknown repository scope" in item.value for item in app.text)
    assert any("Scoped answer [1]" in item.value for item in app.get("html"))
    assert any(item.value == "Retrieved sources" for item in app.subheader)
    assert any(
        f"[1] Repository · alpha · [id: {repository['id']}] · README.md · lines 1-2" in item.label
        for item in app.expander
    )
    assert not any("not repository-grounded" in item.value for item in app.caption), [
        item.value for item in app.caption
    ]


def test_general_start_failure_reports_general_scope(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_ui.api_client import APIClientError, RAGAPIClient

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    requests = []

    def reject_start(_self, **request):
        requests.append(request)
        raise APIClientError("The request body or parameters are invalid.", code="invalid_input")

    monkeypatch.setattr(RAGAPIClient, "start_answer", reject_start)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    app.text_area[0].set_value("Show me hello world in HTML")
    button(app, "Ask").click().run()

    assert not app.exception
    assert requests[0]["repository_scope"] == "none"
    assert requests[0]["method"] == "Agent"
    assert any(
        "Failed request scope: Agent scope: No repository"
        in "".join(inspect_markdown(item.value).text)
        for item in app.caption
    )
    assert app.session_state["last_search_failure_request"][0] == "Agent scope: No repository"


def test_general_mermaid_preview_is_isolated_and_unverified(tmp_path, monkeypatch):
    configure_app(monkeypatch, tmp_path / "empty-repository-root", tmp_path)
    (tmp_path / "empty-repository-root").mkdir()
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    decisions = iter(
        [
            '{"action":"show_mermaid","content":"flowchart LR\\nA --> B"}',
            '{"action":"finish","answer":"Here is the diagram."}',
        ]
    )
    monkeypatch.setitem(
        sys.modules,
        "langchain_ollama",
        SimpleNamespace(
            ChatOllama=lambda **_kwargs: SimpleNamespace(
                invoke=lambda _prompt: SimpleNamespace(content=next(decisions))
            )
        ),
    )
    previews = []
    monkeypatch.setattr(
        "rag_ui.mermaid.render_mermaid_previews",
        lambda _client, diagrams, **_kwargs: previews.extend(diagrams),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    assert any(item.value == "Chat" for item in app.title)
    app.text_area[0].set_value("Show a simple diagram")
    button(app, "Ask").click().run()

    assert not app.exception
    assert [item.code for item in previews] == ["flowchart LR\nA --> B"]
    assert any("unverified" in item.value.lower() for item in app.caption)
    assert any("not repository-grounded" in item.value for item in app.caption)
    assert any("flowchart LR" in item.value for item in app.code)
    assert {item.label for item in app.expander} >= {
        "1. Show Mermaid — displayed",
        "2. Finish — answered",
    }


def test_general_code_is_visible_while_agent_is_still_running(tmp_path, monkeypatch):
    configure_app(monkeypatch, tmp_path / "empty-root", tmp_path)
    (tmp_path / "empty-root").mkdir()
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    waiting = Event()
    release = Event()
    calls = []

    def invoke(_prompt):
        calls.append(1)
        if len(calls) == 1:
            return SimpleNamespace(
                content='{"action":"show_code","language":"html","content":"<h1>Hello</h1>"}'
            )
        waiting.set()
        assert release.wait(5)
        return SimpleNamespace(content='{"action":"finish","answer":"Done."}')

    monkeypatch.setitem(
        sys.modules,
        "langchain_ollama",
        SimpleNamespace(ChatOllama=lambda **_kwargs: SimpleNamespace(invoke=invoke)),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    app._manual_answer = True
    app.text_area[0].set_value("Show hello world")
    try:
        button(app, "Ask").click().run()
        assert waiting.wait(3)
        app.run()
        assert not app.exception
        assert any("<h1>Hello</h1>" in item.value for item in app.code)
        assert any("Partial, unverified" in item.value for item in app.caption)
        assert any("Running" in item.value and "Tool steps" in item.value for item in app.caption)
        assert "1. Show code — displayed" in {item.label for item in app.expander}
        assert "last_answer" not in app.session_state
    finally:
        release.set()


@pytest.mark.parametrize("show_first", [False, True])
def test_agent_failed_agent_preserves_partial_code(tmp_path, monkeypatch, show_first):
    configure_app(monkeypatch, tmp_path / "empty-root", tmp_path)
    (tmp_path / "empty-root").mkdir()
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    decisions = iter(
        (
            ['{"action":"show_code","language":"html","content":"<h1>Hello</h1>"}']
            if show_first
            else []
        )
        + ['{"action":"execute","content":"unapproved"}']
    )
    monkeypatch.setitem(
        sys.modules,
        "langchain_ollama",
        SimpleNamespace(
            ChatOllama=lambda **_kwargs: SimpleNamespace(
                invoke=lambda _prompt: SimpleNamespace(content=next(decisions))
            )
        ),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    app.text_area[0].set_value("Show hello world")
    button(app, "Ask").click().run()

    assert not app.exception
    assert any("<h1>Hello</h1>" in item.value for item in app.code) is show_first
    assert any("Partial, unverified" in item.value for item in app.caption)
    assert any("Failed" in item.value and "Tool steps" in item.value for item in app.caption)
    assert any(item.value == "Agent activity" for item in app.subheader)
    assert ("1. Show code — displayed" in {item.label for item in app.expander}) is show_first
    assert not any("Finish — answered" in item.label for item in app.expander)
    assert "last_answer" not in app.session_state


def test_general_cancelled_agent_preserves_partial_code(tmp_path, monkeypatch):
    configure_app(monkeypatch, tmp_path / "empty-root", tmp_path)
    (tmp_path / "empty-root").mkdir()
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    waiting = Event()
    release = Event()
    calls = []

    def invoke(_prompt):
        calls.append(1)
        if len(calls) == 1:
            return SimpleNamespace(
                content='{"action":"show_code","language":"html","content":"<h1>Hello</h1>"}'
            )
        waiting.set()
        assert release.wait(5)
        return SimpleNamespace(content='{"action":"finish","answer":"Done."}')

    monkeypatch.setitem(
        sys.modules,
        "langchain_ollama",
        SimpleNamespace(ChatOllama=lambda **_kwargs: SimpleNamespace(invoke=invoke)),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Agent").run()
    app._manual_answer = True
    app.text_area[0].set_value("Show hello world")
    try:
        button(app, "Ask").click().run()
        assert waiting.wait(3)
        app.run()
        worker = app.session_state["answer_job"]["worker"]
        button(app, "Stop").click().run()
        release.set()
        assert worker._done.wait(3)
        app.run()
        assert not app.exception
        assert any("<h1>Hello</h1>" in item.value for item in app.code)
        assert any("Partial, unverified" in item.value for item in app.caption)
        assert any("Cancelled" in item.value and "Tool steps" in item.value for item in app.caption)
        assert "1. Show code — displayed" in {item.label for item in app.expander}
        assert not any("Finish — answered" in item.label for item in app.expander)
        assert "last_answer" not in app.session_state
    finally:
        release.set()


def test_agent_mode_remains_available_when_repository_discovery_fails(tmp_path, monkeypatch):
    from rag_repo.api.services import APIServiceError, RAGServices

    configure_app(monkeypatch, tmp_path / "unavailable-repository-root", tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    discovery_calls = []

    def fail_discovery(_self):
        discovery_calls.append("called")
        raise APIServiceError("Repository configuration failed.")

    monkeypatch.setattr(
        RAGServices,
        "discover",
        fail_discovery,
    )
    monkeypatch.setitem(
        sys.modules,
        "langchain_ollama",
        SimpleNamespace(
            ChatOllama=lambda **_kwargs: SimpleNamespace(
                invoke=lambda _prompt: SimpleNamespace(
                    content='{"action":"finish","answer":"Agent answer."}'
                ),
            )
        ),
    )

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert discovery_calls == ["called"]
    selectbox(app, "Search & answer mode").select("Agent").run()
    app.text_area[0].set_value("Answer without repository access.")
    button(app, "Ask").click().run()

    assert not app.exception
    assert app.session_state["last_answer"][4] == "Agent answer."
    assert discovery_calls == ["called"]
    assert button(app, "Refresh repository list")
    assert button(app, "Ask").disabled is False
    assert any("stStatusWidgetRunningIcon" in item.value for item in app.markdown)


@pytest.mark.parametrize("model_available", [True, False])
def test_initial_index_build_shows_progress_then_restores_ask(
    repository, tmp_path, monkeypatch, fake_embeddings, model_available
):
    from rag_ui.api_client import APIClientError

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr(
        "urllib.request.urlopen",
        model_ready if model_available else lambda *args, **kwargs: BytesIO(b'{"models":[]}'),
    )
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()

    def blocked_build(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return build_index(*args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", blocked_build)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app._manual_index_build = True
    try:
        app.run()
        assert started.wait(5)
        app.run()
        assert any("Building index" in item.value for item in app.subheader)
        assert any("Indexing in progress." in item.value for item in app.main.info)
        assert not app.main.progress
        assert app.sidebar.progress
        if not model_available:
            assert any("until the model is ready" in item.value for item in app.main.info)
        assert not app.text_area
        assert button(app, "Cancel index build")
        client = app.session_state["rag_api_client"]
        get_job = client.job

        def unavailable_job(_job_id):
            raise APIClientError("Temporary status failure.", code="unavailable")

        monkeypatch.setattr(client, "job", unavailable_job)
        app.run()
        state = next(iter(app.session_state["repository_index_states"].values()))
        assert not state.get("index_build_error")
        assert any("Temporary status failure" in item.value for item in app.main.error)
        monkeypatch.setattr(client, "job", get_job)
        app.run()
        assert any("Indexing in progress." in item.value for item in app.main.info)
        release.set()
        app._manual_index_build = False
        app.run()
        assert not app.exception
        assert button(app, "Ask").disabled is (not model_available)
    finally:
        release.set()


def test_initial_index_build_reports_expired_status(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_ui.api_client import APIClientError

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()

    def blocked_build(*args, **kwargs):
        started.set()
        assert release.wait(10)
        return build_index(*args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", blocked_build)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app._manual_index_build = True
    try:
        app.run()
        assert started.wait(5)

        def expired_job(_job_id):
            raise APIClientError("Job expired.", code="result_expired")

        monkeypatch.setattr(app.session_state["rag_api_client"], "job", expired_job)
        app.run()
        assert any("no longer known" in item.value for item in app.main.error)
        assert any("termination is unconfirmed" in item.value for item in app.main.error)
    finally:
        release.set()


@pytest.mark.parametrize("name", ["EMBEDDING_REUSE", "EMBEDDING_CPU_TUNE"])
def test_invalid_embedding_configuration_is_reported(
    repository, tmp_path, monkeypatch, fake_embeddings, name
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv(name, "invalid")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert any(
        f"{name} must be 0 or 1" in "".join(inspect_markdown(error.value).text)
        for error in app.error
    )
    assert not (tmp_path / "index" / "current").exists()


def test_opt_in_cpu_tuning_is_used_for_missing_embeddings(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setenv("EMBEDDING_CPU_TUNE", "1")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    samples = []

    @contextmanager
    def tuning(backend, directory, *, enabled):
        assert backend is fake_embeddings
        assert directory == tmp_path / "index"
        assert enabled
        yield samples.append

    monkeypatch.setattr("rag_repo.core.cpu_tuning.cpu_tuning_session", tuning)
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

    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: CountingEmbeddings())
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    batches.clear()
    button(app, "Build / refresh index").click().run()
    assert not app.exception
    assert sum(map(len, batches)) == 2


def test_api_rejects_concurrent_index_builds(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    build_started = Event()
    allow_build = Event()
    build_count = 0

    def blocked_build(*args, **kwargs):
        nonlocal build_count
        build_count += 1
        build_started.set()
        assert allow_build.wait(timeout=5)
        return build_index(*args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", blocked_build)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(lambda: AppTest.from_file(str(APP_PATH)).run())
        assert build_started.wait(timeout=5)
        second = AppTest.from_file(str(APP_PATH)).run()
        assert any("Indexing in progress." in item.value for item in second.main.info)
        assert selectbox(second, "Repository").disabled
        assert button(second, "Build / refresh index").disabled
        assert build_count == 1
        allow_build.set()
        first_app = first.result(timeout=15)
        second.run()

    assert build_count == 1
    assert not first_app.exception
    assert any("Index ready" in item.value for item in first_app.markdown)
    assert not second.exception
    assert any("Index ready" in item.value for item in second.markdown)
    assert not button(second, "Ask").disabled


def test_failed_auto_build_waits_for_explicit_retry(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)

    def fail_build(*args, **kwargs):
        raise RuntimeError("embedding service unavailable")

    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", fail_build)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert any("Index build failed" in item.value for item in app.error)
    assert any("Index build failed." in item.value for item in app.main.error)
    app.run()
    assert sum("Index build failed" in item.value for item in app.main.error) == 1
    assert sum("Index build failed" in item.value for item in app.sidebar.error) == 1

    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: answer)
    checks = []

    def tracked_check(root, metadata):
        checks.append(root)
        return index_is_current(root, metadata)

    monkeypatch.setattr("rag_repo.core.scanner.index_is_current", tracked_check)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.run()
    status_check_count = len(checks)
    assert status_check_count >= 2
    assert set(checks) == {repository}
    assert not button(app, "Ask").disabled

    app.text_area[0].set_value("How does telemetry work?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert len(checks) >= status_check_count + 2
    assert checks[-2:] == [repository, repository]
    assert any(answer in item.value for item in app.get("html"))
    assert not any(answer == item.value for item in app.markdown)
    timing_text = "\n".join(item.value for item in app.caption)
    for label in ("Repository check:", "Retrieval:", "Model response:", "Total:"):
        assert label in timing_text


def test_uncited_answer_has_separate_warning(repository, tmp_path, monkeypatch, fake_embeddings):
    from rag_repo.core.retrieval import NO_CITATION_WARNING

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.answer_question",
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.iterative_search",
        fake_iterative_search,
    )
    calls = []

    def answer(_question, _sources, _generate):
        calls.append("narrative")
        return "MQTT [1]."

    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", answer)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.evaluate_evidence",
        lambda *args, **kwargs: calls.append("iterative")
        or ([1], "Telemetry arrives through MQTT [1].", []),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select(method).run()
    ask(app)

    assert not app.exception
    assert calls == ["iterative" if method == "Iterative" else "narrative"]
    assert any(item.value == "Answer" for item in app.subheader)
    if method == "Iterative":
        selectbox(app, "Search & answer mode").select("Semantic").run()
        assert any(item.value == "Answer" for item in app.subheader)


@pytest.mark.parametrize("no_sources", [True, False])
def test_iterative_empty_evidence_is_labeled_as_status(
    repository, tmp_path, monkeypatch, fake_embeddings, no_sources
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.iterative_search",
        lambda question, candidates, *args, **kwargs: fake_iterative_search(
            question, [] if no_sources else candidates, *args, **kwargs
        ),
    )
    if not no_sources:
        monkeypatch.setattr(
            "rag_repo.core.retrieval.evaluate_evidence",
            lambda *args, **kwargs: ([], f"Insufficient evidence\n\n{NO_CITATION_WARNING}", []),
        )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert any(item.value == "Evidence status" for item in app.subheader)
    assert not any(item.value == "Answer" for item in app.subheader)
    expected = "No relevant source material was found." if no_sources else "Insufficient evidence"
    assert any(expected in item.value for item in app.get("html"))
    has_unverified_assessment = any(
        "Unverified model assessment" in item.value for item in app.warning
    )
    assert has_unverified_assessment is not no_sources


def test_iterative_explanation_can_report_insufficient(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.core.retrieval import NO_CITATION_WARNING

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.iterative_search", fake_iterative_search)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.evaluate_evidence",
        lambda *args, **kwargs: ([1], f"Insufficient evidence\n\n{NO_CITATION_WARNING}", []),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.iterative_search",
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
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert not app.error
    assert len(requests) == 1
    assert requests[0]["format"]["properties"]["claims"]["type"] == "array"
    assert all(request["num_predict"] == 2_048 for request in requests)
    assert any("Telemetry uses MQTT. [1]" in item.value for item in app.get("html"))
    evidence = next(
        item for item in app.expander if item.label.startswith("Selected source excerpt")
    )
    assert not evidence.proto.expanded
    assert evidence.code


@pytest.mark.parametrize("search_method", ["Semantic", "Keyword", "Hybrid"])
@pytest.mark.parametrize("all_repositories", [False, True])
def test_search_displays_six_sources_with_nearby_doc_code_mix(
    repository, tmp_path, monkeypatch, fake_embeddings, search_method, all_repositories
):
    from rag_repo.core.chunking import Chunk
    from rag_repo.core.retrieval import Source

    if all_repositories:
        configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    else:
        configure_app(monkeypatch, repository, tmp_path)
        monkeypatch.setattr("urllib.request.urlopen", model_ready)
        monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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
    monkeypatch.setattr(f"rag_repo.core.indexing.{names[search_method]}", retrieve)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select(search_method).run()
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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
    monkeypatch.setattr("rag_repo.core.retrieval.iterative_search", iterative)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.answer_question",
        lambda _question, _sources, generate, **_kwargs: generate("answer"),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Answer model").select(model).run()
    selectbox(app, "Search & answer mode").select(search_method).run()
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    class FakeChatOllama:
        def __init__(self, **kwargs):
            pass

        def invoke(self, prompt):
            return SimpleNamespace(content="{", response_metadata={"done_reason": "length"})

    def iterative(_question, _candidates, generate, **kwargs):
        generate("initial assessment")
        pytest.fail("truncated response should not be accepted")

    monkeypatch.setitem(sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama))
    monkeypatch.setattr("rag_repo.core.retrieval.iterative_search", iterative)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert any("Answer request failed." in item.value for item in app.text)


def test_iterative_displays_ambiguous_source_as_code(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.core.chunking import Chunk
    from rag_repo.core.retrieval import Source

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    ambiguous = Source("repo", Chunk("guide.md", 1, 1, 'content" [2] "more'))
    monkeypatch.setattr(
        "rag_repo.core.retrieval.iterative_search",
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
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert not app.error
    assert any("Some source lines may be incomplete" in item.value for item in app.caption)
    evidence = next(
        item for item in app.expander if item.label.startswith("Selected source excerpt")
    )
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
        monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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
    monkeypatch.setattr("rag_repo.core.retrieval.iterative_search", iterative)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.evaluate_evidence",
        lambda *args, **kwargs: ([], f"Insufficient evidence\n\n{NO_CITATION_WARNING}", []),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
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
    from rag_repo.core.chunking import Chunk
    from rag_repo.core.retrieval import Source

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.iterative_search",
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
    selectbox(app, "Search & answer mode").select("Iterative").run()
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.evaluate_evidence", lambda *args, **kwargs: ([1], "Answer [1]", [])
    )
    monkeypatch.setattr(
        "rag_repo.core.retrieval.iterative_search",
        fake_iterative_search,
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)

    assert not app.exception
    evidence = next(
        item for item in app.expander if item.label.startswith("Selected source excerpt")
    )
    assert evidence.code[0].value.rstrip("\r") == "MQTT telemetry and HTTP polling."


def test_iterative_displays_all_evidence_and_literal_model_assessments(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.api.answer_worker import AnswerResult
    from rag_repo.core.chunking import Chunk
    from rag_repo.core.retrieval import Source

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)

    assert not app.exception
    evidence = [item for item in app.expander if item.label.startswith("Selected source excerpt")]
    assert [item.label for item in evidence] == [
        "Selected source excerpt [3] · third-repo · nested/c.py · lines 7-9",
        "Selected source excerpt [1] · first-repo · a.md · lines 2-3",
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
    assert (
        len([item for item in app.expander if item.label.startswith("Selected source excerpt")])
        == 2
    )


def test_supporting_evidence_notes_missing_context(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.iterative_search",
        fake_iterative_search,
    )
    monkeypatch.setattr(
        "rag_repo.core.retrieval.evaluate_evidence",
        lambda *args, **kwargs: ([1], "Answer [1]", []),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)

    assert not app.exception
    evidence = next(
        item for item in app.expander if item.label.startswith("Selected source excerpt")
    )
    assert any("wider context" in item.value for item in evidence.caption)


def test_iterative_expands_selected_indexed_chunk_before_explaining(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    text = "first\n" + "A" * 1100 + "\n" + "B" * 1100 + "\nend"
    (repository / "README.md").write_bytes(text.encode("utf-8"))
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def iterative(question, candidates, *args, **kwargs):
        middle = [item for item in candidates if item.chunk.path == "README.md"][1]
        return fake_iterative_search(question, [middle], *args, **kwargs)

    def evaluate(_question, sources, _generate, **_kwargs):
        assert sources[0].chunk.text == "A" * 1100 + "\n" + "B" * 1100 + "\n"
        return [1], "Answer [1]", []

    monkeypatch.setattr("rag_repo.core.retrieval.iterative_search", iterative)
    monkeypatch.setattr("rag_repo.core.retrieval.evaluate_evidence", evaluate)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)

    assert not app.exception
    assert not app.error
    evidence = next(
        item for item in app.expander if item.label.startswith("Selected source excerpt")
    )
    assert "lines 2-3" in evidence.label
    assert not evidence.warning


def test_agent_generated_mermaid_is_previewed_with_shared_limit(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.core.chunking import Chunk
    from rag_repo.core.retrieval import Source

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    previews = []
    monkeypatch.setattr(
        "rag_ui.mermaid.render_mermaid_previews",
        lambda _client, diagrams, **kwargs: previews.append((diagrams, kwargs)),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.session_state["last_answer"] = (
        "example",
        "Agent",
        "model",
        "Show a diagram",
        "Example [1]:\n```mermaid\nflowchart LR\nA --> B\n```",
        [Source("example", Chunk("README.md", 1, 3, "```mermaid\ngraph TD\nX --> Y\n```"))],
    )
    app.run()

    assert not app.exception
    assert len(previews) == 2
    assert previews[0][0][0].code == "flowchart LR\nA --> B"
    assert "generated" in previews[0][0][0].label.lower()
    assert previews[1][0][0].code == "graph TD\nX --> Y"
    assert previews[0][1]["active_sources"] == {"flowchart LR\nA --> B", "graph TD\nX --> Y"}
    assert "flowchart LR" in app.get("html")[0].value
    assert any("unverified" in item.value.lower() for item in app.caption)


def test_generated_mermaid_previews_share_three_diagram_limit_with_sources(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.core.chunking import Chunk
    from rag_repo.core.retrieval import Source

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    previews = []
    monkeypatch.setattr(
        "rag_ui.mermaid.render_mermaid_previews",
        lambda _client, diagrams, **_kwargs: previews.extend(diagrams),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    answer = "\n".join(f"```mermaid\ngraph {number}\n```" for number in range(4))
    app.session_state["last_answer"] = (
        "example",
        "Agent",
        "model",
        "Show diagrams",
        answer,
        [Source("example", Chunk("README.md", 1, 3, "```mermaid\ngraph source\n```"))],
    )
    app.run()

    assert not app.exception
    assert [diagram.code for diagram in previews] == ["graph 0", "graph 1", "graph 2"]
    assert [diagram.label for diagram in previews] == [
        "generated diagram 1 (unverified)",
        "generated diagram 2 (unverified)",
        "generated diagram 3 (unverified)",
    ]
    assert any("Additional generated diagrams" in item.value for item in app.caption)
    assert "preview limit reached" in next(
        item.label for item in app.expander if "README.md" in item.label
    )


def test_retrieved_mermaid_source_gets_preview_and_keeps_citation(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    diagram = "```mermaid\nflowchart LR\n  A --> B\n```"
    (repository / "README.md").write_text(f"Architecture:\n{diagram}\n", encoding="utf-8")
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: "Flow [1]")
    previews = []

    def capture_previews(client, diagrams, **_kwargs):
        previews.append((client, diagrams))
        st.caption("Diagram preview")

    monkeypatch.setattr("rag_ui.mermaid.render_mermaid_previews", capture_previews)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("What is the architecture?")
    button(app, "Ask").click().run()

    assert not app.exception
    assert len(previews) == 1
    assert hasattr(previews[0][0], "render_mermaid")
    assert len(previews[0][1]) == 1
    assert previews[0][1][0].code == "flowchart LR\n  A --> B"
    assert "README.md" in previews[0][1][0].label
    source = next(item for item in app.expander if "README.md" in item.label)
    assert "Mermaid diagram" in source.label
    assert any(item.value == "Diagram preview" for item in source.caption)
    assert not any(item.value == "Mermaid diagram previews" for item in app.subheader)
    app.session_state["mermaid_preview_cache"] = {"flowchart LR": b"png"}
    start_new_chat(app)
    assert "mermaid_preview_cache" not in app.session_state


def test_retrieved_mermaid_previews_are_limited_per_answer(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    diagrams = "\n".join(f"```mermaid\ngraph {number}\n```" for number in range(5))
    (repository / "README.md").write_text(f"Architecture:\n{diagrams}\n", encoding="utf-8")
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: "Flow [1]")
    previews = []
    monkeypatch.setattr(
        "rag_ui.mermaid.render_mermaid_previews",
        lambda _client, diagrams, **_kwargs: previews.extend(diagrams),
    )

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("What is the architecture?")
    button(app, "Ask").click().run()

    assert not app.exception
    assert [preview.code for preview in previews] == ["graph 0", "graph 1", "graph 2"]
    source = next(item for item in app.expander if "README.md" in item.label)
    assert "preview limit reached" in source.label


def test_sources_beyond_preview_limit_still_identify_their_diagrams(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    for number in range(4):
        (repository / f"diagram{number}.md").write_text(
            f"```mermaid\ngraph {number}\n```\n", encoding="utf-8"
        )
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.indexing.search",
        lambda _index, chunks, *_args, **_kwargs: sorted(
            (chunk for chunk in chunks if chunk.path.startswith("diagram")),
            key=lambda chunk: chunk.path,
        ),
    )
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: "Flow [1]")
    previews = []
    monkeypatch.setattr(
        "rag_ui.mermaid.render_mermaid_previews",
        lambda _client, diagrams, **_kwargs: previews.extend(diagrams),
    )

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("What are the diagrams?")
    button(app, "Ask").click().run()

    assert not app.exception
    sources = [item for item in app.expander if "diagram" in item.label]
    assert len(sources) == 4
    assert all("Mermaid diagram" in item.label for item in sources)
    assert "preview limit reached" in sources[3].label
    assert [preview.code for preview in previews] == ["graph 0", "graph 1", "graph 2"]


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

    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", unexpected_embeddings)
    monkeypatch.setattr("rag_repo.core.indexing.search", unexpected_query)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", unexpected_query)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    (repository / "README.md").write_text("Changed content", encoding="utf-8")

    app.text_area[0].set_value("How does telemetry work?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert any("Repository files changed" in item.value for item in app.warning)
    assert any("Open the sidebar" in item.value for item in app.warning)
    assert button(app, "Ask").disabled
    assert "last_question_timings" not in app.session_state


def test_empty_question_does_not_scan_or_query(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)

    def unexpected_work(*args, **kwargs):
        raise AssertionError("An empty question must not scan or query")

    monkeypatch.setattr("rag_repo.core.scanner.scan_repository", unexpected_work)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", unexpected_work)
    monkeypatch.setattr("rag_repo.core.indexing.search", unexpected_work)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    button(app, "Ask").click().run()

    assert not app.exception
    assert any("Enter a question" in item.value for item in app.error)


def test_compact_question_form_preserves_multiline_input(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    questions = []

    def answer(question, sources, generate):
        questions.append(question)
        return "Answer [1]"

    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert button(app, "Ask").proto.shortcut == "ctrl+enter"
    assert "from anywhere" in button(app, "Ask").help
    app.text_area[0].set_value("How does telemetry work?\nInclude the transport.")
    button(app, "Ask").click().run()

    assert not app.exception
    assert questions == ["How does telemetry work?\nInclude the transport."]


@pytest.mark.parametrize("mode", ["Semantic", "Keyword", "Hybrid", "Iterative", "Agent"])
def test_example_prompts_follow_mode_without_replacing_draft(
    mode, repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("My unsent draft")
    selectbox(app, "Search & answer mode").select(mode).run()
    assert len(app.get("popover")) == 1
    assert not any(item.label == "Example prompts" for item in app.expander)

    repository_examples = [
        "Where is configuration loaded?",
        "Explain how requests are handled.",
        "How do I run the tests?",
        "Show me the code that starts the application.",
        "What UI frameworks are used in this repository?",
    ]
    general_examples = [
        "Show me HTML code for Hello World.",
        "Create a Mermaid diagram for an HTML Hello World page.",
        "Explain what an API is.",
        "Write a Python function that reverses a string.",
    ]
    labels = [item.label for item in app.button]
    expected, excluded = (
        (general_examples, repository_examples)
        if mode == "Agent"
        else (repository_examples, general_examples)
    )
    assert all(example in labels for example in expected)
    assert not any(example in labels for example in excluded)
    assert app.text_area[0].value == "My unsent draft"
    app.run()
    assert app.text_area[0].value == "My unsent draft"
    assert not app.exception


@pytest.mark.parametrize(
    ("mode", "example"),
    [
        ("Semantic", "What UI frameworks are used in this repository?"),
        ("Agent", "Show me HTML code for Hello World."),
    ],
)
def test_selecting_example_populates_question_without_submitting(
    mode, example, repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select(mode).run()
    app.text_area[0].set_value("Existing draft")
    button(app, example).click().run()

    assert not app.exception
    assert app.text_area[0].value == example
    assert "answer_job" not in app.session_state
    assert "last_answer" not in app.session_state
    assert app.session_state["example_prompts_revision"] == 1
    assert len(app.get("popover")) == 1
    app.run()
    assert app.text_area[0].value == example
    assert len(app.get("popover")) == 1


def test_selected_example_can_be_edited_and_submitted(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    questions = []

    def answer(question, sources, generate):
        questions.append(question)
        return "Answer [1]"

    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.session_state["restore_question"] = "Older question"
    button(app, "Where is configuration loaded?").click().run()
    assert app.text_area[0].value == "Where is configuration loaded?"
    assert questions == []
    app.text_area[0].set_value("Where is configuration loaded in this application?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert questions == ["Where is configuration loaded in this application?"]


def test_answer_formats_markdown_without_active_untrusted_content(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    answer = (
        "1. **Telemetry** uses `MQTT` [1].\n\n"
        "![image](https://example.invalid/leak) "
        "[link](https://example.invalid/) <https://example.invalid/> "
        '<img src="https://example.invalid/leak" onerror="alert(1)">\n\n'
        "[1]: https://example.invalid/"
    )
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: answer)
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def failed_model(*args):
        if failure == "ollama":
            from ollama import ResponseError

            raise ResponseError("![untrusted](https://example.invalid/leak)", 404)
        raise RuntimeError("model failed")

    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", failed_model)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("How?")
    button(app, "Ask").click().run()

    assert not app.exception
    assert any("Answer request failed." in item.value for item in app.text)
    assert not any("example.invalid" in item.value for item in app.markdown)
    assert any("Total:" in item.value and "Model response:" in item.value for item in app.caption)


@pytest.mark.parametrize("stage", ["check", "retrieval"])
def test_early_failure_shows_skipped_timing_phases(
    repository, tmp_path, monkeypatch, fake_embeddings, stage
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def failed(*args, **kwargs):
        raise RuntimeError("phase failed")

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    if stage == "check":
        monkeypatch.setattr("rag_repo.core.scanner.index_is_current", failed)
        app.run()
        assert button(app, "Ask").disabled
        assert any("Index unavailable or incompatible" in item.value for item in app.error)
        return
    monkeypatch.setattr("rag_repo.core.indexing.search", failed)
    app.text_area[0].set_value("How?")
    button(app, "Ask").click().run()

    assert not app.exception
    assert any("Answer request failed." in item.value for item in app.text)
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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


@pytest.mark.parametrize("method", ["Semantic", "Agent"])
def test_ask_shows_model_loading_then_answers_original_question(
    repository, tmp_path, monkeypatch, fake_embeddings, method
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.answer_question", lambda *_args: "Original answer [1]"
    )
    monkeypatch.setattr(
        "rag_repo.api.answer_worker.run_agent_harness",
        lambda **_kwargs: AgentResult("Original answer.", [], [], "answered"),
    )
    started, release = Event(), Event()
    calls = []

    def load(_service, model, cancelled=None):
        calls.append(model)
        started.set()
        assert release.wait(10)
        return {"model": model, "state": "load_request_completed"}

    monkeypatch.setattr("rag_repo.api.services.RAGServices.load_model", load)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select(method).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        client = app.session_state["rag_api_client"]
        get_job = client.job

        def job_with_phase_time(job_id):
            job = get_job(job_id)
            if job.get("progress", {}).get("phase") == "Loading model":
                job["progress"].update(elapsed=10.0, phase_elapsed=2.0)
            return job

        monkeypatch.setattr(client, "job", job_with_phase_time)
        app.run()
        assert not app.exception
        assert any(item.label.startswith("Loading model") for item in app.status)
        assert any(item.label.endswith("2.0s") for item in app.status)
        assert button(app, "Stop")
        assert app.session_state["answer_job"]["question"] == "How does the MQTT controller work?"
        assert not app.session_state.get("model_load_job_id")
        release.set()
        app._manual_answer = False
        app.run()
        assert not app.exception
        assert calls == ["phi4"]
        assert "Original answer" in app.session_state["last_answer"][4]
    finally:
        release.set()


def test_ask_model_load_failure_preserves_question(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.api.services import ModelLoadTimeout

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def fail_load(*_args, **_kwargs):
        raise ModelLoadTimeout("Ollama model load exceeded its 120-second deadline.")

    monkeypatch.setattr("rag_repo.api.services.RAGServices.load_model", fail_load)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert not app.exception
    assert app.text_area[0].value == "How does the MQTT controller work?"
    assert any("120-second deadline" in item.value for item in app.text)
    assert "last_answer" not in app.session_state


def test_stop_during_ask_model_load_keeps_question(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.api.services import APIServiceError

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    started = Event()

    def load(_service, _model, cancelled=None):
        started.set()
        assert cancelled.wait(10)
        raise APIServiceError("Model load cancelled.")

    monkeypatch.setattr("rag_repo.api.services.RAGServices.load_model", load)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        worker = app.session_state["answer_job"]["worker"]
        button(app, "Stop").click().run()
        assert worker._done.wait(5)
        app._manual_answer = False
        app.run()
        assert not app.exception
        assert worker.cancelled()
        assert "last_answer" not in app.session_state
        assert app.text_area[0].value == "How does the MQTT controller work?"
    finally:
        if app.session_state.get("answer_job"):
            app.session_state["answer_job"]["worker"].cancel()


def test_stop_discards_late_result_and_waits_for_worker(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()
    calls = []

    def blocked_answer(worker, **kwargs):
        calls.append(kwargs["question"])
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Late answer")

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", blocked_answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]
        assert job["worker"].lease_timeout_seconds == 120
        heartbeats = []
        api_client = app.session_state["rag_api_client"]
        jobs = api_client.test_app.state.jobs
        heartbeat = jobs.heartbeat

        def track_heartbeat(job_id):
            heartbeats.append(1)
            return heartbeat(job_id)

        monkeypatch.setattr(jobs, "heartbeat", track_heartbeat)
        assert button(app, "Stop")
        assert not button(app, "Stop").proto.shortcut
        assert app.text_area[0].value == "How does the MQTT controller work?"
        assert button(app, "Where is configuration loaded?").disabled
        assert button(app, "Build / refresh index").disabled
        assert button(app, "Load model").disabled
        assert button(app, "Recheck model").disabled
        assert any('stStatusWidget"]:has(' in item.value for item in app.markdown)
        button(app, "Stop").click().run()
        assert button(app, "Stopping...").disabled
        assert button(app, "Where is configuration loaded?").disabled
        assert heartbeats
        assert app.text_area[0].value == "How does the MQTT controller work?"
        assert any(
            "Cancellation requested" in item.value and "API worker exits" in item.value
            for item in app.info
        )
        with monkeypatch.context() as blocked:
            blocked.setattr(
                "rag_repo.core.indexing.load_index",
                lambda *args, **kwargs: pytest.fail("active rerun must not reload the index"),
            )
            blocked.setattr(
                "urllib.request.urlopen",
                lambda *args, **kwargs: pytest.fail("active rerun must not contact Ollama"),
            )
            previous_heartbeats = len(heartbeats)
            selectbox(app, "Search & answer mode").select("Hybrid").run()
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
    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Completed answer")

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", blocked_answer)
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
    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", answer)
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
        assert any(
            "completed request timing:" in item.value and "Total: 1.00s" in item.value
            for item in app.caption
        )
        assert app.session_state["chat_history"][0]["timings"] == {"Total": 1.0}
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
        start_new_chat(app)
        assert "last_question_timings" not in app.session_state
        assert "last_question_timing_request" not in app.session_state
        assert not any("request timing:" in item.value for item in app.caption)
    finally:
        release.set()


@pytest.mark.parametrize("stage_is_stop", [False, True])
def test_iterative_stop_stage_remains_visible_without_duplication(
    repository, tmp_path, monkeypatch, fake_embeddings, stage_is_stop
):
    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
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
    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)
    assert app.session_state["last_search_failure"] == "Answer request failed."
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
        assert len(app.session_state["chat_history"]) == 1
        assert app.session_state["chat_history"][0]["outcome"] == "failed"
        button(app, "Stop").click().run()
        release.set()
        assert job["worker"]._done.wait(5)
        app.run()
        assert "last_search_failure" not in app.session_state
        assert "last_failed_iterative_details" not in app.session_state
        turns = app.session_state["chat_history"]
        assert [turn["outcome"] for turn in turns] == ["failed", "cancelled"]
        assert turns[1]["details"] == {}
        assert turns[1]["error"] is None
    finally:
        release.set()


def test_start_failure_does_not_relabel_previous_success_timings(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def answer(worker, **kwargs):
        result = AnswerResult(answer="Previous answer", timings={"Total": 42.0})
        worker.publish(result)
        return result

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert app.session_state["last_question_timings"] == {"Total": 42.0}

    def busy(worker):
        from rag_repo.api.answer_worker import AnswerWorkerBusyError

        raise AnswerWorkerBusyError()

    monkeypatch.setattr("rag_repo.api.answer_worker.AnswerWorker.start", busy)
    ask(app)
    assert app.session_state["last_answer"][4] == "Previous answer"
    assert app.session_state["last_search_failure"] == (
        "The assistant is busy. Wait for another answer to finish."
    )
    assert "last_question_timings" not in app.session_state
    assert "last_question_timing_request" not in app.session_state
    assert app.session_state["chat_history"][0]["timings"] == {"Total": 42.0}
    assert app.session_state["chat_history"][1]["timings"] == {}
    assert sum("request timing:" in item.value.lower() for item in app.caption) == 1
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def busy(_worker):
        raise RuntimeError("The assistant is busy.")

    monkeypatch.setattr("rag_repo.api.answer_worker.AnswerWorker.start", busy)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert any(item.value.startswith("Failed request: ") for item in app.text)
    start_new_chat(app)
    assert "last_search_failure" not in app.session_state
    assert "last_search_failure_request" not in app.session_state
    assert not any(item.value.startswith("Failed request: ") for item in app.text)


@pytest.mark.parametrize("change", ["scope", "index", "files"])
def test_active_answer_is_not_promoted_after_scope_or_index_changes(
    tmp_path, monkeypatch, fake_embeddings, change
):
    from rag_repo.api.answer_worker import AnswerResult

    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    started, release = Event(), Event()

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Obsolete answer")

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", blocked_answer)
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
        app.run()
        assert "last_answer" not in app.session_state
        messages = [
            item.value for group in (app.error, app.info, app.warning, app.text) for item in group
        ]
        assert any(
            "changed" in message.lower()
            or "discarded" in message.lower()
            or "termination is unconfirmed" in message.lower()
            for message in messages
        )
    finally:
        release.set()


def test_worker_capacity_failure_is_reported(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def busy(_worker):
        from rag_repo.api.answer_worker import AnswerWorkerBusyError

        raise AnswerWorkerBusyError()

    monkeypatch.setattr("rag_repo.api.answer_worker.AnswerWorker.start", busy)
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
    from rag_repo.api.answer_worker import AnswerResult, AnswerWorker

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    if previous_answer:
        monkeypatch.setattr(
            "rag_repo.api.answer_worker.answer",
            lambda _worker, **_kwargs: AnswerResult(answer="Previous answer"),
        )
        ask(app)
    monkeypatch.setattr("rag_repo.api.answer_worker.answer", blocked_answer)
    monkeypatch.setattr(AnswerWorker, "start", partial_start)
    app._manual_answer = True
    try:
        ask(app)
        job = app.session_state["answer_job"]
        assert job["cancelled"]
        assert button(app, "Stopping...").disabled
        assert app.session_state["last_search_failure"] == "Answer startup failed."
        assert any("Answer startup failed." in item.value for item in app.text)
        if previous_answer:
            assert button(app, "New chat").disabled
            assert any(
                item.value
                == "Previous answer; the latest request failed to start. Cleanup is in progress."
                for item in app.warning
            )
        release.set()
        assert job["worker"]._done.wait(5)
        app.run()
        assert not button(app, "Ask").disabled
        assert any("Answer startup failed." in item.value for item in app.text)
        assert app.session_state["latest_answer_attempt"] == "failed"
        assert not any("latest request was stopped" in item.value for item in app.warning)
        if previous_answer:
            assert app.session_state["last_answer"][4] == "Previous answer"
            assert button(app, "New chat").disabled
            next(
                item
                for item in app.checkbox
                if item.label == "Confirm discarding unsaved chat changes"
            ).check().run()
            assert not button(app, "New chat").disabled
            assert any(
                item.value == "Previous answer; the latest request failed." for item in app.warning
            )
        else:
            assert "last_answer" not in app.session_state
    finally:
        release.set()


def test_expired_api_answer_lease_reports_cancellation(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Late answer")

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", blocked_answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]
        client = app.session_state["rag_api_client"]
        record = client.test_app.state.jobs._jobs[job["job_id"]]
        record.heartbeat_deadline = monotonic() - 1
        app.run()
        assert any(
            "Cancellation requested" in item.value and "termination is unconfirmed" in item.value
            for item in app.info
        )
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

    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", blocked_answer)
    first = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    second = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    first._manual_answer = second._manual_answer = True
    try:
        selectbox(first, "Search & answer mode").select("Iterative").run()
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
    from rag_repo.api.answer_worker import AnswerResult

    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    started, release = Event(), Event()

    def blocked_answer(worker, **kwargs):
        started.set()
        assert release.wait(10)
        return AnswerResult(answer="Obsolete answer")

    monkeypatch.setattr("rag_repo.api.answer_worker.answer", blocked_answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app._manual_answer = True
    try:
        ask(app)
        assert started.wait(5)
        job = app.session_state["answer_job"]

        def unavailable(*args, **kwargs):
            raise OSError("repository disappeared")

        monkeypatch.setattr("rag_repo.core.repository.discover_repositories", unavailable)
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
    from rag_repo.api.answer_worker import AnswerResult
    from streamlit.runtime.scriptrunner import get_script_run_ctx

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

    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", create)
    monkeypatch.setattr("rag_repo.api.answer_worker.answer", work)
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
    assert selectbox(app, "Repository").value == "All repositories"
    assert button(app, "Build / refresh index").disabled
    assert button(app, "Ask").disabled
    assert not (tmp_path / "index").exists()

    selectbox(app, "Repository").select("alpha").run()
    assert not app.exception
    assert (index_directory(tmp_path / "index", repositories[0]) / "current").is_file()
    assert not index_directory(tmp_path / "index", repositories[1]).exists()
    assert not (tmp_path / "index" / "current").exists()
    assert selectbox(app, "Repository").value == "alpha"
    app.run()
    assert not button(app, "Ask").disabled


def test_all_repositories_checks_every_index_before_search_and_displays_repository_sources(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    checks = []
    events = []
    from rag_repo.core.indexing import search_all

    def check(root, metadata):
        checks.append(root)
        events.append("check")
        return index_is_current(root, metadata)

    def retrieve(*args, **kwargs):
        assert set(checks) == {repo.path for repo in repositories}
        events.append("search")
        return search_all(*args, **kwargs)

    def answer(question, sources, generate):
        assert {source.repository for source in sources} == {"alpha", "beta"}
        events.append("answer")
        return "Both repositories [1]"

    monkeypatch.setattr("rag_repo.core.scanner.index_is_current", check)
    monkeypatch.setattr("rag_repo.core.indexing.search_all", retrieve)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", answer)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    status_check_count = len(checks)
    assert status_check_count >= 2
    assert set(checks[-2:]) == {repo.path for repo in repositories}
    ask(app)

    assert not app.exception
    search_position = events.index("search")
    answer_position = events.index("answer")
    assert search_position < answer_position
    assert events[:search_position].count("check") >= 4
    assert events[answer_position + 1 :].count("check") >= 2
    assert events[-2:] == ["check", "check"]
    assert any("alpha" in item.label and "README.md" in item.label for item in app.expander)
    assert any("beta" in item.label and "README.md" in item.label for item in app.expander)


@pytest.mark.parametrize("failure", ["missing", "corrupt", "stale", "check"])
def test_all_repositories_blocks_partial_answers(tmp_path, monkeypatch, fake_embeddings, failure):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    beta = repositories[1]
    directory = index_directory(tmp_path / "index", beta)

    def unexpected_work(*args, **kwargs):
        raise AssertionError("An incomplete scope must never retrieve or generate")

    monkeypatch.setattr("rag_repo.core.indexing.search_all", unexpected_work)
    monkeypatch.setattr("rag_repo.core.indexing.search", unexpected_work)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", unexpected_work)
    if failure == "missing":
        (directory / "current").unlink()
    elif failure == "corrupt":
        (directory / "current").write_text("invalid", encoding="utf-8")
    elif failure == "check":

        def failed_check(root, metadata):
            if root == beta.path:
                raise OSError("permission denied")
            return True

        monkeypatch.setattr("rag_repo.core.scanner.index_is_current", failed_check)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    if failure in ("stale", "check"):
        (beta.path / "README.md").write_text("Changed content", encoding="utf-8")
        if failure == "check":
            app.run()
        else:
            app.run()
    assert not app.exception
    messages = [
        item.value for group in (app.error, app.info, app.warning, app.text) for item in group
    ]
    if failure == "stale":
        assert button(app, "Ask").disabled
    else:
        assert (
            any("beta" in message and "Build index" in message for message in messages)
            or failure in {"check", "corrupt"}
            and any("beta" in message and "incompatible" in message for message in messages)
        )
    assert button(app, "Ask").disabled


def test_repository_build_errors_and_initial_attempts_are_isolated(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=False)
    from rag_repo.core.indexing import build_index as real_build

    attempts = []

    def fail_alpha(scan, root, *args, **kwargs):
        attempts.append(root.name)
        if root.name == "alpha":
            raise RuntimeError("alpha embedding failure")
        return real_build(scan, root, *args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", fail_alpha)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Repository").select("alpha").run()
    assert any("Index build failed." in item.value for item in app.error)
    selectbox(app, "Repository").select("beta").run()
    assert not app.exception
    assert not app.error
    assert not button(app, "Ask").disabled
    selectbox(app, "Repository").select("alpha").run()
    assert attempts == ["alpha", "beta"]
    assert any("Index build failed." in item.value for item in app.error)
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

    monkeypatch.setattr("rag_repo.core.scanner.scan_repository", unexpected_work)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", unexpected_work)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert button(app, "Ask").disabled
    assert any(
        "example/beta" in item.value and "repository-sync" in item.value for item in app.error
    )
    selectbox(app, "Repository").select("example/beta").run()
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert selectbox(app, "Repository").value == "example/alpha"
    assert (tmp_path / "index" / "current").is_file()


def test_stale_repository_does_not_block_another_single_repository(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    (repositories[0].path / "README.md").write_text("Changed MQTT content", encoding="utf-8")
    ask(app)
    assert button(app, "Ask").disabled

    selectbox(app, "Repository").select("beta").run()
    assert not app.exception
    assert not button(app, "Ask").disabled
    ask(app)
    assert any("Answer [1]" in item.value for item in app.get("html"))

    selectbox(app, "Repository").select("alpha").run()
    assert button(app, "Ask").disabled
    button(app, "Build / refresh index").click().run()
    assert not app.exception
    assert not button(app, "Ask").disabled
    selectbox(app, "Repository").select("All repositories").run()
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert any("Invalid model list" in item.value for item in app.text)
    assert button(app, "Ask").disabled


def test_answer_survives_switch_with_scope_and_can_be_cleared(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    app.text_area[0].set_value("A different question").run()
    selectbox(app, "Repository").select("alpha").run()
    assert any("Answer [1]" in item.value for item in app.get("html"))
    assert any(item.value == "How does the MQTT controller work?" for item in app.text)
    assert not any(item.label == "Answered question" for item in app.expander)
    assert any("Semantic · All repositories" in item.value for item in app.text)
    start_new_chat(app)
    assert not any("Answer [1]" in item.value for item in app.get("html"))


def test_scope_index_size_limit_blocks_partial_answer(tmp_path, monkeypatch, fake_embeddings):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    from rag_repo.core.indexing import index_storage_size

    size = index_storage_size(index_directory(tmp_path / "index", repositories[0]))
    monkeypatch.setattr("rag_repo.core.indexing.MAX_SCOPE_INDEX_BYTES", size)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert not button(app, "Ask").disabled
    ask(app)
    assert not app.exception
    messages = [item.value for group in (app.error, app.text) for item in group]
    assert any("scope exceeds the index size limit" in item.lower() for item in messages), messages
    assert "last_answer" not in app.session_state


def test_skips_remain_visible_after_rerun(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    (repository / "binary.md").write_bytes(b"\0")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.run()
    assert not app.exception
    assert any("files skipped" in item.value for item in app.markdown)
    assert any(item.value.startswith("binary.md: binary") for item in app.text)


def test_all_scope_groups_index_details_by_repository(tmp_path, monkeypatch, fake_embeddings):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=False)
    for repository in repositories:
        (repository.path / f"{repository.label}-binary.md").write_bytes(b"\0")
        build_index(
            scan_repository(repository.path),
            repository.path,
            index_directory(tmp_path / "index", repository),
            MODEL,
            fake_embeddings,
        )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    groups = [
        container
        for container in app.get("container")
        if getattr(container, "key", None)
        in {"index_group_" + repo.identity for repo in repositories}
    ]
    assert len(groups) == 2
    for repository in repositories:
        group = next(group for group in groups if group.key == "index_group_" + repository.identity)
        values = [str(getattr(element, "value", "")) for element in group]
        assert any(repository.label in value for value in values)
        assert any("Index ready" in value for value in values)
        assert any("Indexed:" in value for value in values)
        assert any(f"{repository.label}-binary.md" in value for value in values)
        assert [expander.label for expander in group.expander] == ["Skipped files"]
        assert app.button(key=f"refresh_index_{repository.identity}").label == "Refresh index"
        assert not any(
            f"{other.label}-binary.md" in value
            for other in repositories
            if other != repository
            for value in values
        )


def test_all_scope_refreshes_only_explicit_repository_without_changing_scope(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    calls = []
    start = client.start_index_build

    def record_start(repository_id):
        calls.append(repository_id)
        return start(repository_id)

    monkeypatch.setattr(client, "start_index_build", record_start)
    (repositories[0].path / "README.md").write_text("Changed content", encoding="utf-8")
    app.run()
    assert button(app, "Ask").disabled
    app.button(key=f"refresh_index_{repositories[0].identity}").click().run()
    assert not app.exception
    assert calls == [repositories[0].identity]
    assert selectbox(app, "Repository").value == "All repositories"
    assert not button(app, "Ask").disabled


def test_all_scope_missing_index_requires_explicit_build(tmp_path, monkeypatch, fake_embeddings):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=False)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert selectbox(app, "Repository").value == "All repositories"
    assert not any(index_directory(tmp_path / "index", repo).exists() for repo in repositories)
    assert button(app, "Ask").disabled
    action = app.button(key=f"refresh_index_{repositories[0].identity}")
    assert action.label == "Build index"
    action.click().run()
    assert not app.exception
    assert selectbox(app, "Repository").value == "All repositories"
    assert index_directory(tmp_path / "index", repositories[0]).exists()
    assert not index_directory(tmp_path / "index", repositories[1]).exists()
    assert button(app, "Ask").disabled


def test_all_scope_active_refresh_controls_stay_with_its_repository(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    started, release = Event(), Event()
    build = build_index

    def blocked_build(*args, **kwargs):
        started.set()
        assert release.wait(30)
        return build(*args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", blocked_build)
    app._manual_index_build = True
    try:
        app.button(key=f"refresh_index_{repositories[0].identity}").click().run()
        assert started.wait(5)
        group = app.get_by_key(f"index_group_{repositories[0].identity}")
        assert any(item.label == "Cancel index build" for item in group.button)
        assert any("Index build" in item.value for item in group.info)
        assert button(app, "Ask").disabled
        assert selectbox(app, "Repository").value == "All repositories"
        client = app.session_state["rag_api_client"]
        cancel = client.cancel_job
        monkeypatch.setattr(client, "cancel_job", lambda _job_id: {"state": "running"})
        next(item for item in group.button if item.label == "Cancel index build").click().run()
        group = app.get_by_key(f"index_group_{repositories[0].identity}")
        assert any("not accepted" in item.value for item in group.warning)
        retry = next(item for item in group.button if item.label == "Cancel index build")
        monkeypatch.setattr(client, "cancel_job", cancel)
        retry.click().run()
        group = app.get_by_key(f"index_group_{repositories[0].identity}")
        assert any("cancellation requested" in item.value for item in group.info)
    finally:
        release.set()


def test_all_scope_refresh_failure_is_owned_by_target(tmp_path, monkeypatch, fake_embeddings):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]

    def fail_start(_repository_id):
        raise RuntimeError("specific refresh failure")

    monkeypatch.setattr(client, "start_index_build", fail_start)
    state = app.session_state["repository_index_states"][repositories[0].identity]
    state["last_scan_skipped"] = ["old-build-file.md"]
    app.button(key=f"refresh_index_{repositories[0].identity}").click().run()
    assert not app.exception
    group = app.get_by_key(f"index_group_{repositories[0].identity}")
    assert any("specific refresh failure" in item.value for item in group.error)
    assert not any("old-build-file.md" in item.value for item in group.text)
    other = app.get_by_key(f"index_group_{repositories[1].identity}")
    assert not other.error
    assert selectbox(app, "Repository").value == "All repositories"


def test_all_scope_refresh_waits_and_can_be_cancelled_if_slot_is_taken(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    jobs = client.test_app.state.jobs
    active_job_id, _ = jobs.admit(
        operation="index-build",
        session_id=client.session_id,
        client_token=client.token,
        idempotency_key="all-scope-index-slot-race",
        request={"repository_id": repositories[1].identity},
    )
    try:
        app.button(key=f"refresh_index_{repositories[0].identity}").click().run()
        state = app.session_state["repository_index_states"][repositories[0].identity]
        assert state.get("pending_index_build_request")
        assert selectbox(app, "Repository").value == "All repositories"
        assert button(app, "Ask").disabled
        assert app.button(key=f"refresh_index_{repositories[1].identity}").disabled
        button(app, "Cancel pending refresh").click().run()
        assert not state.get("pending_index_build_request")
        assert not state.get("waiting_for_index_build")
    finally:
        jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})


def test_all_scope_successful_queued_retry_clears_previous_error(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    state = app.session_state["repository_index_states"][repositories[0].identity]
    state["index_build_error"] = "previous failure"
    jobs = client.test_app.state.jobs
    active_job_id, _ = jobs.admit(
        operation="index-build",
        session_id=client.session_id,
        client_token=client.token,
        idempotency_key="all-scope-index-error-retry",
        request={"repository_id": repositories[1].identity},
    )
    try:
        app.button(key=f"refresh_index_{repositories[0].identity}").click().run()
        assert state.get("pending_index_build_request")
        jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})
        app.run()
        assert not app.exception
        assert not state.get("index_build_error")
        assert selectbox(app, "Repository").value == "All repositories"
    finally:
        jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})


def test_busy_refresh_cancel_preserves_previous_failure_details(
    tmp_path, monkeypatch, fake_embeddings
):
    from rag_ui.api_client import APIClientError

    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    state = app.session_state["repository_index_states"][repositories[0].identity]
    state["index_build_error"] = "previous failure"
    state["last_scan_skipped"] = ["previous-skipped-file.md"]
    jobs = client.test_app.state.jobs
    active_job_id = None

    def become_busy(_repository_id):
        nonlocal active_job_id
        active_job_id, _ = jobs.admit(
            operation="index-build",
            session_id=client.session_id,
            client_token=client.token,
            idempotency_key="busy-refresh-preserves-error",
            request={"repository_id": repositories[1].identity},
        )
        raise APIClientError("busy", code="busy")

    monkeypatch.setattr(client, "start_index_build", become_busy)
    try:
        app.button(key=f"refresh_index_{repositories[0].identity}").click().run()
        assert state.get("pending_index_build_request")
        button(app, "Cancel pending refresh").click().run()
        group = app.get_by_key(f"index_group_{repositories[0].identity}")
        assert any("previous failure" in item.value for item in group.error)
        assert any("previous-skipped-file.md" in item.value for item in group.text)
    finally:
        if active_job_id is not None:
            jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})


@pytest.mark.parametrize("empty_message", [False, True])
def test_repository_status_failure_prevents_single_index_refresh(
    repository, tmp_path, monkeypatch, fake_embeddings, empty_message
):
    from rag_ui.api_client import APIClientError

    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    calls = []

    def fail_status():
        if empty_message:
            raise OSError()
        raise APIClientError("discovery unavailable")

    monkeypatch.setattr(client, "repositories", fail_status)
    monkeypatch.setattr(
        client, "start_index_build", lambda repository_id: calls.append(repository_id)
    )
    button(app, "Build / refresh index").click().run()
    assert not app.exception
    assert button(app, "Build / refresh index").disabled
    assert not calls


def test_all_scope_stale_group_displays_last_index_skip_count(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=False)
    (repositories[0].path / "binary.md").write_bytes(b"\0")
    for repo in repositories:
        build_index(
            scan_repository(repo.path),
            repo.path,
            index_directory(tmp_path / "index", repo),
            MODEL,
            fake_embeddings,
        )
    (repositories[0].path / "README.md").write_text("Changed", encoding="utf-8")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    group = app.get_by_key(f"index_group_{repositories[0].identity}")
    assert any(
        "last index" in item.value.lower() and "skipped" in item.value for item in group.caption
    )


def test_sidebar_keeps_index_warnings_and_details_below_model(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    (repository / "binary.md").write_bytes(b"\0")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    elements = list(app.sidebar)

    def position(predicate):
        return next(index for index, element in enumerate(elements) if predicate(element))

    ready = position(lambda element: "Index ready" in str(getattr(element, "value", "")))
    warning = position(lambda element: "files skipped" in str(getattr(element, "value", "")))
    model = position(lambda element: getattr(element, "value", None) == "Model")
    search = position(lambda element: getattr(element, "label", None) == "Search & answer mode")
    context_heading = position(
        lambda element: getattr(element, "value", None) == "Context / repository"
    )
    repository = position(lambda element: getattr(element, "label", None) == "Repository")
    index = position(lambda element: getattr(element, "value", None) == "Index")
    details = position(lambda element: str(getattr(element, "value", "")).startswith("Indexed:"))
    refresh = position(lambda element: getattr(element, "label", None) == "Build / refresh index")
    assert model < index < ready and model < warning
    assert search < context_heading < repository < model < index < details < refresh
    dropdown = selectbox(app, "Search & answer mode").proto
    modes = dropdown.DESCRIPTOR.fields_by_name["filter_mode"].enum_type.values_by_number
    assert modes[dropdown.filter_mode].name == "FILTER_MODE_NONE"
    assert "Lockfiles may still be selected" in dropdown.help


def test_index_notices_appear_under_sidebar_index(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.session_state["index_build_notices"] = ["Index cancellation could not be confirmed."]
    app.run()
    elements = list(app.sidebar)
    index = next(
        i for i, element in enumerate(elements) if getattr(element, "value", None) == "Index"
    )
    notice = next(
        i
        for i, element in enumerate(elements)
        if "Index cancellation could not be confirmed." in str(getattr(element, "value", ""))
    )
    assert index < notice


def test_secret_skips_are_visible_when_no_files_can_be_indexed(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    for path in (repository / "README.md", repository / "module.cs"):
        path.write_text('api_key = "synthetic-value-1234"', encoding="utf-8")
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.run()
    assert not app.exception
    assert any("No indexable text" in item.value for item in app.error)
    assert any(item.value == "README.md: suspected secret" for item in app.text)
    assert not (tmp_path / "index" / "current").exists()


def test_model_recheck_clears_cached_status(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    running = []
    requests_made = []

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            return BytesIO(json.dumps({"models": running}).encode())
        return model_list("phi4:latest", "other:latest")

    def preload(url, **kwargs):
        requests_made.append((url, kwargs))
        running.append({"name": "other:latest", "size": 100, "size_vram": 100})
        return model_load_response({"done": True, "done_reason": "load"})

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
            {
                "json": {"model": "other:latest", "stream": False},
                "timeout": (5, 120),
                "stream": True,
                "headers": {"Accept-Encoding": "identity"},
                "allow_redirects": False,
            },
        )
    ]
    assert any(item.value == "Model allocation (last checked): GPU" for item in app.caption)


def test_active_index_build_locks_repository_selection(tmp_path, monkeypatch, fake_embeddings):
    from rag_ui.api_client import APIClientError

    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=False)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    started, release = Event(), Event()
    build = build_index

    def blocked_build(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return build(*args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", blocked_build)
    client = app.session_state["rag_api_client"]
    statuses = client.repositories()["repositories"]
    identities = {item["label"]: item["id"] for item in statuses}
    start_index_build = client.start_index_build
    requested_repositories = []

    def track_index_build(repository_id):
        requested_repositories.append(repository_id)
        return start_index_build(repository_id)

    monkeypatch.setattr(client, "start_index_build", track_index_build)
    app._manual_index_build = True
    try:
        selectbox(app, "Repository").select("alpha").run()
        assert started.wait(5)
        alpha_job = app.session_state["repository_index_states"][identities["alpha"]][
            "api_index_job"
        ]

        beta_state = app.session_state["repository_index_states"][identities["beta"]]
        assert "api_index_job" not in beta_state
        assert requested_repositories == [identities["alpha"]]
        assert selectbox(app, "Repository").disabled
        assert button(app, "Build / refresh index").disabled
        assert app.session_state["rag_api_client"].test_app.state.jobs._index_count == 1
        assert (index_directory(tmp_path / "index", repositories[1]) / "current").exists() is False
        get_job = client.job

        def unavailable_job(_job_id):
            raise APIClientError("Temporary status failure.", code="unavailable")

        monkeypatch.setattr(client, "job", unavailable_job)
        app.run()
        alpha_state = app.session_state["repository_index_states"][identities["alpha"]]
        assert not alpha_state.get("index_build_error")
        assert any(
            "alpha" in item.value and "Temporary status failure" in item.value
            for item in app.main.error
        )
        monkeypatch.setattr(client, "job", get_job)
    finally:
        client = app.session_state.get("rag_api_client")
        if client is not None and "alpha_job" in locals():
            client.cancel_job(alpha_job)
        release.set()


def test_missing_index_defers_automatic_build_until_another_session_finishes(
    tmp_path, monkeypatch, fake_embeddings
):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=True)
    first = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    first_client = first.session_state["rag_api_client"]
    repository_ids = {
        item["label"]: item["id"] for item in first_client.repositories()["repositories"]
    }
    second = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(second, "Repository").select("beta").run()
    (index_directory(tmp_path / "index", repositories[1]) / "current").unlink()
    started, release = Event(), Event()
    build = build_index

    def blocked_alpha(scan, root, *args, **kwargs):
        if root == repositories[0].path:
            started.set()
            assert release.wait(5)
        return build(scan, root, *args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", blocked_alpha)
    first_job = first_client.start_index_build(repository_ids["alpha"])
    assert started.wait(5)

    second._manual_index_build = True
    second_client = second.session_state["rag_api_client"]
    second_requests = []
    start_second = second_client.start_index_build
    monkeypatch.setattr(
        second_client,
        "start_index_build",
        lambda repository_id: second_requests.append(repository_id) or start_second(repository_id),
    )

    try:
        second.run()
        assert second_requests == []
        assert any("another index build" in item.value.lower() for item in second.info)
        assert any("Waiting to build index" in item.value for item in second.subheader)
        assert selectbox(second, "Repository").disabled
        assert not second.text_area
        release.set()
        deadline = monotonic() + 5
        first_status = None
        while monotonic() < deadline:
            first_status = first_client.job(first_job["id"])
            if first_status["state"] not in {"running", "cancelling"}:
                break
            sleep(0.01)
        assert first_status is not None and first_status["state"] == "success"
        second._manual_index_build = False
        second.run()
        assert second_requests == [repository_ids["beta"]]
        assert (tmp_path / "index" / "repositories" / repository_ids["beta"] / "current").is_file()
    finally:
        release.set()


def test_ready_index_controls_reenable_after_another_sessions_build(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    repository_id = client.repositories()["repositories"][0]["id"]
    jobs = client.test_app.state.jobs
    active_job_id, _ = jobs.admit(
        operation="index-build",
        session_id=client.session_id,
        client_token=client.token,
        idempotency_key="ready-index-other-session-build",
        request={"repository_id": repository_id},
    )
    try:
        app.run()
        assert button(app, "Build / refresh index").disabled
        assert button(app, "Ask").disabled
        assert any("Indexing in progress." in item.value for item in app.main.info)
        assert selectbox(app, "Repository").disabled

        jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})
        app.run()
        assert not button(app, "Build / refresh index").disabled
        assert not button(app, "Ask").disabled
    finally:
        jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})


def test_index_busy_race_retries_explicit_refresh_request(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    repository_id = client.repositories()["repositories"][0]["id"]
    second_client = client.__class__(client.base_url, token=client.token)
    second_client.ensure_session()
    build_started, release = Event(), Event()
    build = build_index

    def blocked_build(*args, **kwargs):
        build_started.set()
        assert release.wait(5)
        return build(*args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", blocked_build)
    start_index = client.start_index_build
    other_job_id = None
    injected_race = False
    accepted_job_ids = []

    def race_start(repository_identity):
        nonlocal other_job_id, injected_race
        if not injected_race:
            injected_race = True
            other_job = second_client.start_index_build(repository_identity)
            other_job_id = other_job["id"]
            assert build_started.wait(5)
        result = start_index(repository_identity)
        accepted_job_ids.append(result["id"])
        return result

    monkeypatch.setattr(client, "start_index_build", race_start)
    try:
        button(app, "Build / refresh index").click().run()

        assert app.session_state["repository_index_states"][repository_id].get(
            "waiting_for_index_build"
        )
        assert button(app, "Build / refresh index").disabled
        assert any(
            "waiting for the current index build to finish" in item.value.lower()
            for item in app.info
        )
        assert selectbox(app, "Repository").disabled
        release.set()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            status = second_client.job(other_job_id)
            if status["state"] not in {"running", "cancelling"}:
                break
            sleep(0.01)
        app.run()
        assert not app.exception
        assert len(accepted_job_ids) == 1
        assert client.job(accepted_job_ids[0])["state"] == "success"
        assert not button(app, "Ask").disabled
        assert not app.session_state["repository_index_states"][repository_id].get(
            "waiting_for_index_build"
        )
    finally:
        release.set()


def test_pending_refresh_waits_until_current_answer_finishes(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    import rag_repo.api.answer_worker as answer_worker

    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    repository_id = client.repositories()["repositories"][0]["id"]
    jobs = client.test_app.state.jobs
    accepted_job_ids = []
    start_index = client.start_index_build

    def record_index_start(identity):
        api_job = start_index(identity)
        accepted_job_ids.append(api_job["id"])
        return api_job

    monkeypatch.setattr(client, "start_index_build", record_index_start)
    answer_started, release_answer = Event(), Event()
    answer_job_id = None
    active_job_id = None
    try:
        generate = answer_worker.generate

        def blocked_generate(*args, **kwargs):
            answer_started.set()
            assert release_answer.wait(5)
            return generate(*args, **kwargs)

        class FakeChatOllama:
            def __init__(self, **_kwargs):
                pass

            def invoke(self, prompt):
                if "Evidence options (JSON):" in prompt:
                    return SimpleNamespace(content=evaluated_response(prompt, "Answer"))
                return SimpleNamespace(content="Answer [1]")

        monkeypatch.setitem(
            sys.modules, "langchain_ollama", SimpleNamespace(ChatOllama=FakeChatOllama)
        )
        monkeypatch.setattr(answer_worker, "generate", blocked_generate)
        app._manual_answer = True
        ask(app)
        assert answer_started.wait(5)
        answer_job_id = app.session_state["answer_job"]["job_id"]

        state = app.session_state["repository_index_states"][repository_id]
        state["pending_index_build_request"] = True
        state["waiting_for_index_build"] = True
        state["initial_index_attempted"] = True
        state["repository_label"] = "Synthetic repository"
        active_job_id, _ = jobs.admit(
            operation="index-build",
            session_id=client.session_id,
            client_token=client.token,
            idempotency_key="refresh-waits-for-answer",
            request={"repository_id": repository_id},
        )
        app.run()
        jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})
        app.run()

        assert app.session_state["answer_job"]["job_id"] == answer_job_id
        assert not app.session_state["answer_job"]["cancelled"]
        assert state.get("pending_index_build_request")
        assert accepted_job_ids == []
        assert any(
            "after your current answer finishes" in item.value.lower()
            for item in (*app.info, *app.caption)
        )
        release_answer.set()
        deadline = monotonic() + 5
        while monotonic() < deadline:
            answer_status = client.job(answer_job_id)
            if answer_status["state"] not in {"running", "cancelling"}:
                break
            sleep(0.01)
        assert answer_status["state"] == "success", answer_status
        app._manual_answer = False
        app.run()
        assert len(accepted_job_ids) == 1
        assert client.job(accepted_job_ids[0])["state"] == "success"
        assert any(
            "earlier index or repository scope" in warning.value.lower() for warning in app.warning
        )
    finally:
        release_answer.set()
        if active_job_id is not None:
            jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})
        if answer_job_id is not None:
            deadline = monotonic() + 5
            while monotonic() < deadline:
                status = client.job(answer_job_id)
                if status["state"] not in {"running", "cancelling"}:
                    break
                sleep(0.01)


def test_all_repository_answer_warns_when_repository_scope_expands(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=True)
    monkeypatch.setitem(
        sys.modules,
        "langchain_ollama",
        SimpleNamespace(
            ChatOllama=lambda **_kwargs: SimpleNamespace(
                invoke=lambda prompt: SimpleNamespace(
                    content=evaluated_response(prompt, "Answer")
                    if "Evidence options (JSON):" in prompt
                    else "Answer [1]"
                )
            )
        ),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert selectbox(app, "Repository").value == "All repositories"
    ask(app)
    assert app.session_state["last_answer"][0] == "All repositories"

    added_repository = tmp_path / "repositories" / "gamma"
    added_repository.mkdir()
    subprocess.run(["git", "init", "-q", str(added_repository)], check=True)
    (added_repository / "README.md").write_text("New repository content.\n", encoding="utf-8")
    app.run()

    assert any(
        "earlier index or repository scope" in warning.value.lower() for warning in app.warning
    )


def test_api_answer_uses_generation_pinned_by_backend_after_refresh_race(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setitem(
        sys.modules,
        "langchain_ollama",
        SimpleNamespace(
            ChatOllama=lambda **_kwargs: SimpleNamespace(
                invoke=lambda prompt: SimpleNamespace(
                    content=evaluated_response(prompt, "Answer")
                    if "Evidence options (JSON):" in prompt
                    else "Answer [1]"
                )
            )
        ),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    repository_id = client.repositories()["repositories"][0]["id"]
    previous_generation = client.repositories()["repositories"][0]["index"]["generation"]
    start_answer = client.start_answer

    def refresh_then_start(**payload):
        build_index(
            scan_repository(repository),
            repository,
            tmp_path / "index",
            MODEL,
            fake_embeddings,
        )
        return start_answer(**payload)

    monkeypatch.setattr(client, "start_answer", refresh_then_start)
    app.text_area[0].set_value("How does the MQTT controller work?")
    button(app, "Ask").click().run()

    pinned = app.session_state["last_answer_generations"]
    assert pinned[0][0] == repository_id
    assert pinned[0][1] != previous_generation
    assert app.session_state["latest_answer_attempt"] == "completed"
    assert not any(
        "earlier index or repository scope" in warning.value.lower() for warning in app.warning
    )


def test_pending_refresh_can_be_cancelled_before_the_slot_opens(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    build_index(scan_repository(repository), repository, tmp_path / "index", MODEL, fake_embeddings)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    repository_id = client.repositories()["repositories"][0]["id"]
    jobs = client.test_app.state.jobs
    active_job_id = None
    start_index = client.start_index_build

    def reject_until_slot_is_free(identity):
        nonlocal active_job_id
        if active_job_id is None:
            active_job_id, _ = jobs.admit(
                operation="index-build",
                session_id=client.session_id,
                client_token=client.token,
                idempotency_key="cancel-pending-refresh",
                request={"repository_id": identity},
            )
        return start_index(identity)

    monkeypatch.setattr(client, "start_index_build", reject_until_slot_is_free)
    try:
        button(app, "Build / refresh index").click().run()
        state = app.session_state["repository_index_states"][repository_id]
        assert state.get("pending_index_build_request")

        jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})
        button(app, "Cancel pending refresh").click().run()
        assert not state.get("pending_index_build_request")
        assert not state.get("waiting_for_index_build")
        assert any("pending index refresh cancelled" in item.value.lower() for item in app.info)

        app.run()
        assert not state.get("api_index_job")
        assert not button(app, "Build / refresh index").disabled
    finally:
        if active_job_id is not None:
            jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})


@pytest.mark.parametrize("remove_all_repositories", [False, True])
def test_removed_repository_reports_cancelled_pending_refresh(
    tmp_path, monkeypatch, fake_embeddings, remove_all_repositories
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=True)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Repository").select("beta").run()
    client = app.session_state["rag_api_client"]
    repository_status = client.repositories()
    beta_id = next(
        item["id"] for item in repository_status["repositories"] if item["label"] == "beta"
    )
    jobs = client.test_app.state.jobs
    active_job_id = None
    start_index = client.start_index_build

    def reject_until_slot_is_free(identity):
        nonlocal active_job_id
        if active_job_id is None:
            active_job_id, _ = jobs.admit(
                operation="index-build",
                session_id=client.session_id,
                client_token=client.token,
                idempotency_key="remove-pending-refresh",
                request={"repository_id": identity},
            )
        return start_index(identity)

    monkeypatch.setattr(client, "start_index_build", reject_until_slot_is_free)
    try:
        button(app, "Build / refresh index").click().run()
        assert app.session_state["repository_index_states"][beta_id].get(
            "pending_index_build_request"
        )

        list_repositories = client.repositories

        def without_beta():
            status = list_repositories()
            if remove_all_repositories:
                status["repositories"] = []
            else:
                status["repositories"] = [
                    item for item in status["repositories"] if item["id"] != beta_id
                ]
            return status

        monkeypatch.setattr(client, "repositories", without_beta)
        app.run()
        assert any(
            "pending refresh cancelled because the repository was removed" in warning.value.lower()
            for warning in app.warning
        )
        assert beta_id not in app.session_state["repository_index_states"]
        if remove_all_repositories:
            assert any("no repositories found" in error.value.lower() for error in app.error)
    finally:
        if active_job_id is not None:
            jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})


def test_removed_repository_requests_cancellation_for_active_index_job(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=True)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    repository_status = client.repositories()
    beta_id = next(
        item["id"] for item in repository_status["repositories"] if item["label"] == "beta"
    )
    jobs = client.test_app.state.jobs
    job_id, _ = jobs.admit(
        operation="index-build",
        session_id=client.session_id,
        client_token=client.token,
        idempotency_key="removed-active-index-job",
        request={"repository_id": beta_id},
    )
    cancelled = Event()
    jobs.attach_cancel_callback(
        job_id,
        operation="index-build",
        cancel=lambda: cancelled.set() or True,
    )
    app.session_state["repository_index_states"][beta_id] = {
        "api_index_job": job_id,
        "repository_label": "beta",
    }

    list_repositories = client.repositories

    def without_beta():
        status = list_repositories()
        status["repositories"] = [item for item in status["repositories"] if item["id"] != beta_id]
        return status

    monkeypatch.setattr(client, "repositories", without_beta)
    try:
        app.run()
        assert cancelled.is_set()
        assert beta_id not in app.session_state["repository_index_states"]
        assert any(
            "repository removed; index cancellation requested" in warning.value.lower()
            for warning in app.warning
        )
    finally:
        jobs.complete(
            job_id,
            state="cancelled",
            error={"code": "cancelled", "message": "Test cleanup."},
        )


def test_active_index_cancel_remains_available_after_repository_selection_changes(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=True)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    repository_status = client.repositories()
    beta_id = next(
        item["id"] for item in repository_status["repositories"] if item["label"] == "beta"
    )
    jobs = client.test_app.state.jobs
    job_id, _ = jobs.admit(
        operation="index-build",
        session_id=client.session_id,
        client_token=client.token,
        idempotency_key="active-index-cancel-sidebar",
        request={"repository_id": beta_id},
    )
    cancelled = Event()
    jobs.attach_cancel_callback(
        job_id,
        operation="index-build",
        cancel=lambda: cancelled.set() or True,
    )
    state = app.session_state["repository_index_states"][beta_id]
    state.update({"api_index_job": job_id, "repository_label": "beta"})
    app._manual_index_build = True
    try:
        selectbox(app, "Repository").select("alpha").run()
        assert any("beta: Index build is running." in item.value for item in app.info)

        button(app, "Cancel index build").click().run()

        assert cancelled.is_set()
        assert state["index_cancel_requested"]
        assert any("cancellation requested" in item.value.lower() for item in app.info)
    finally:
        jobs.complete(
            job_id,
            state="cancelled",
            error={"code": "cancelled", "message": "Test cleanup."},
        )


def test_queued_refresh_failure_remains_visible_after_selection_change(
    tmp_path, monkeypatch, fake_embeddings
):
    from rag_ui.api_client import APIClientError

    configure_multiple(monkeypatch, tmp_path, fake_embeddings, build=True)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Repository").select("beta").run()
    client = app.session_state["rag_api_client"]
    repository_status = client.repositories()
    beta_id = next(
        item["id"] for item in repository_status["repositories"] if item["label"] == "beta"
    )
    jobs = client.test_app.state.jobs
    active_job_id = None
    start_index = client.start_index_build

    def reject_until_slot_is_free(identity):
        nonlocal active_job_id
        if active_job_id is None:
            active_job_id, _ = jobs.admit(
                operation="index-build",
                session_id=client.session_id,
                client_token=client.token,
                idempotency_key="queued-refresh-visible-error",
                request={"repository_id": identity},
            )
        return start_index(identity)

    monkeypatch.setattr(client, "start_index_build", reject_until_slot_is_free)
    try:
        button(app, "Build / refresh index").click().run()
        assert app.session_state["repository_index_states"][beta_id].get(
            "pending_index_build_request"
        )

        def fail_queued_start(_identity):
            raise APIClientError("Synthetic start failure.", code="index_build_failed")

        monkeypatch.setattr(client, "start_index_build", fail_queued_start)
        jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})
        app.run()

        assert any(
            "beta: queued refresh could not start: synthetic start failure" in warning.value.lower()
            for warning in app.warning
        )
        assert not app.session_state["repository_index_states"][beta_id].get(
            "pending_index_build_request"
        )
        assert not selectbox(app, "Repository").disabled
        selectbox(app, "Repository").select("alpha").run()
        assert any(
            "beta: queued refresh could not start: synthetic start failure" in warning.value.lower()
            for warning in app.warning
        )
        button(app, "Dismiss index notices").click().run()
        assert not app.warning
    finally:
        if active_job_id is not None:
            jobs.complete(active_job_id, state="success", result={"generation": "unchanged"})


def test_index_cancellation_feedback_persists_until_job_stops(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    started, release = Event(), Event()
    build = build_index

    def blocked_build(*args, **kwargs):
        started.set()
        assert release.wait(5)
        return build(*args, **kwargs)

    monkeypatch.setattr("rag_repo.core.indexing.build_index", blocked_build)
    app._manual_index_build = True
    try:
        button(app, "Build / refresh index").click().run()
        assert started.wait(5)
        state = next(iter(app.session_state["repository_index_states"].values()))
        job_id = state["api_index_job"]
        assert button(app, "Build / refresh index").disabled
        assert button(app, "Cancel index build")
        button(app, "Cancel index build").click().run()

        assert not any(item.label == "Cancel index build" for item in app.button)
        assert any("cancellation requested" in item.value.lower() for item in app.info)
        assert [item.value for item in app.main.info] == [
            "Index cancellation requested. See the sidebar for details."
        ]
        assert not app.main.progress
        assert button(app, "Build / refresh index").disabled

        release.set()
        deadline = monotonic() + 5
        job = None
        client = app.session_state["rag_api_client"]
        while monotonic() < deadline:
            job = client.job(job_id)
            if job["state"] not in {"running", "cancelling"}:
                break
            sleep(0.01)
        assert job is not None and job["state"] == "cancelled"
        app.run()
        assert not button(app, "Build / refresh index").disabled
        assert any("Index build cancelled" in item.value for item in app.warning)
    finally:
        release.set()


def test_model_load_cancellation_uses_api_job(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    started = Event()
    release = Event()

    class BlockingRaw:
        closed = False

        def read(self, _size):
            started.set()
            assert release.wait(5)
            return json.dumps({"done": True, "done_reason": "load"}).encode("utf-8")

    raw = BlockingRaw()

    def close_response():
        raw.closed = True
        release.set()

    response = SimpleNamespace(
        raw=raw,
        headers={},
        raise_for_status=lambda: None,
        close=close_response,
    )
    monkeypatch.setattr("requests.post", lambda *args, **kwargs: response)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    client = app.session_state["rag_api_client"]
    job = client.load_model("phi4")
    assert started.wait(5)
    app.session_state["model_load_job_id"] = job["id"]
    app.session_state["model_load_job_model"] = "phi4"
    app.session_state["model_load_started_at"] = perf_counter()
    app._manual_model_load = True
    app.run()
    assert button(app, "Load model").disabled
    assert button(app, "Recheck model").disabled
    assert button(app, "Cancel model load")
    assert button(app, "Cancel model load").click().run() is not None
    deadline = monotonic() + 5
    status = None
    while monotonic() < deadline:
        status = client.job(job["id"])
        if status["state"] not in {"running", "cancelling"}:
            break
        sleep(0.01)
    assert status is not None and status["state"] == "cancelled"
    app.run()
    assert not app.exception
    assert any(
        "backend termination is unconfirmed" in item.value.lower() for item in app.caption
    ), (
        [item.value for item in app.caption],
        [item.value for item in app.info],
        [item.value for item in app.error],
        app.session_state.get("model_load_outcome"),
        app.session_state.get("model_load_job_id"),
    )
    release.set()


def test_removed_repository_state_does_not_disable_index_controls(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.session_state["repository_index_states"]["removed-repository"] = {
        "api_index_job": "orphaned-index-job",
    }
    app._manual_index_build = True

    app.run()

    assert "removed-repository" not in app.session_state["repository_index_states"]
    assert not button(app, "Build / refresh index").disabled


def test_unknown_backend_jobs_release_ui_controls(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    state = next(iter(app.session_state["repository_index_states"].values()))
    state["api_index_job"] = "expired-index-job"
    app.session_state["model_load_job_id"] = "expired-model-job"
    app.session_state["model_load_job_model"] = "phi4"
    app._manual_index_build = True
    app._manual_model_load = True

    app.run()

    assert "api_index_job" not in state
    assert "model_load_job_id" not in app.session_state
    assert not button(app, "Build / refresh index").disabled
    assert not button(app, "Load model").disabled
    assert not button(app, "Recheck model").disabled
    assert any("no longer known" in item.value for item in app.error)


@pytest.mark.parametrize("model_status_response", [b'{"models":[]}', b"[]"])
def test_load_disabled_when_selected_model_unavailable(
    repository, tmp_path, monkeypatch, fake_embeddings, model_status_response
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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
        (
            {"done": True, "done_reason": "load", "error": "load failed"},
            "Ollama model load failed.",
        ),
    ],
)
def test_model_load_failure_is_visible_and_refreshes_allocation(
    repository, tmp_path, monkeypatch, fake_embeddings, failure, message
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    running = []

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            return BytesIO(json.dumps({"models": running}).encode())
        return model_ready()

    def preload(*args, **kwargs):
        running.append({"name": "phi4:latest", "size": 100, "size_vram": 0})
        if isinstance(failure, Exception):
            raise failure
        return model_load_response(failure)

    monkeypatch.setattr("urllib.request.urlopen", ollama_response)
    monkeypatch.setattr("requests.post", preload)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert any(item.value.endswith("Not loaded") for item in app.caption)
    button(app, "Load model").click().run()

    assert not app.exception
    assert any("Model load failed:" in item.value for item in app.error)
    messages = [item.value for group in (app.error, app.text) for item in group]
    assert any(
        message in item
        or "preload timed out" in item
        or "404 model missing" in item
        or "Invalid Ollama model-load response" in item
        or "load failed" in item
        for item in messages
    )
    assert any(item.value == "Model allocation (last checked): CPU" for item in app.caption), (
        [item.value for item in app.caption],
        app.session_state.get("last_api_allocations", {}).get("phi4"),
    )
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    models = []

    def ollama_response(url, **kwargs):
        if url.endswith("/api/ps"):
            return BytesIO(json.dumps({"models": models}).encode())
        return model_ready()

    def answer(*args):
        models.append({"name": "phi4:latest", "size": 100, "size_vram": 100})
        return "Answer [1]"

    monkeypatch.setattr("urllib.request.urlopen", ollama_response)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", answer)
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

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


def test_unset_answer_model_defaults_to_mimo(repository, tmp_path, monkeypatch, fake_embeddings):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.delenv("OLLAMA_MODEL")
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *args, **kwargs: model_list("mimo-v2.6:9b-q4_K_M")
    )
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

    assert not app.exception
    assert selectbox(app, "Answer model").value == "mimo-v2.6:9b-q4_K_M"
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    current_index = tmp_path / "index" / "current"
    assert current_index.is_file()

    def unexpected_rebuild(*args, **kwargs):
        raise AssertionError("Changing answer model must not rebuild the index")

    monkeypatch.setattr("rag_repo.core.indexing.build_index", unexpected_rebuild)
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.indexing.search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "rag_repo.core.indexing.hybrid_search",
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
        "rag_repo.core.retrieval.answer_question",
        lambda question, sources, generate, **kwargs: generate("answer"),
    )

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Answer model").select("qwen2.5-coder:latest").run()
    selectbox(app, "Search & answer mode").select(search_method).run()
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
        monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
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
    selectbox(app, "Search & answer mode").select("Iterative").run()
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.indexing.search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "rag_repo.core.indexing.hybrid_search",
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
    selectbox(app, "Search & answer mode").select("Iterative").run()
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.indexing.search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "rag_repo.core.indexing.hybrid_search",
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
    selectbox(app, "Search & answer mode").select("Iterative").run()
    app.text_area[0].set_value("Where is telemetry?")
    button(app, "Ask").click().run()
    assert not app.exception
    assert any("Answer request failed." in item.value for item in app.text)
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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.indexing.search", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        "rag_repo.core.indexing.hybrid_search",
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
    selectbox(app, "Search & answer mode").select("Iterative").run()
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
        monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert any("Answer [1]" in item.value for item in app.get("html"))

    def unexpected_bootstrap(*_args, **_kwargs):
        pytest.fail("The scope limit must be checked before Hybrid bootstrap")

    monkeypatch.setattr("rag_repo.core.indexing.hybrid_search", unexpected_bootstrap)
    monkeypatch.setattr("rag_repo.core.indexing.hybrid_search_all", unexpected_bootstrap)
    monkeypatch.setattr("rag_repo.core.retrieval.MAX_ITERATIVE_SCOPE_CHUNKS", 1)
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)
    assert not app.exception
    assert any("scope limit" in item.value for item in app.text)
    assert any("Previous answer; the latest request failed" in w.value for w in app.warning)
    monkeypatch.setattr("rag_repo.core.retrieval.MAX_ITERATIVE_SCOPE_CHUNKS", 10_000)

    def failed_bootstrap(*_args, **_kwargs):
        raise RuntimeError("new bootstrap failure")

    monkeypatch.setattr("rag_repo.core.indexing.hybrid_search", failed_bootstrap)
    monkeypatch.setattr("rag_repo.core.indexing.hybrid_search_all", failed_bootstrap)
    ask(app)
    assert any("Answer request failed." in item.value for item in app.text)
    selectbox(app, "Search & answer mode").select("Semantic").run()
    assert any("Previous answer; the latest request failed" in w.value for w in app.warning)
    assert any("Answer request failed." in item.value for item in app.text)
    ask(app)
    assert not any("Previous answer; the latest request failed" in w.value for w in app.warning)


def test_iterative_deadline_after_bootstrap_prevents_planning(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    now = [0.0]
    monkeypatch.setattr("rag_repo.core.retrieval.monotonic", lambda: now[0])

    def slow_bootstrap(_index, chunks, _embeddings, _question, **_kwargs):
        now[0] = 121.0
        return [chunks[0]]

    monkeypatch.setattr("rag_repo.core.indexing.hybrid_search", slow_bootstrap)
    monkeypatch.setattr(
        "rag_repo.core.retrieval.answer_question",
        lambda *_args: pytest.fail("A timed-out bootstrap must not generate an answer"),
    )
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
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
        monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    from rag_repo.core.retrieval import IterativeSearchBudget

    now = [0.0]
    monkeypatch.setattr("rag_repo.core.retrieval.monotonic", lambda: now[0])
    original_check_scope = IterativeSearchBudget.check_scope

    def slow_check_scope(self, sources):
        original_check_scope(self, sources)
        now[0] = 121.0

    def unexpected_bootstrap(*_args, **_kwargs):
        pytest.fail("Bootstrap must not start after the deadline")

    monkeypatch.setattr(IterativeSearchBudget, "check_scope", slow_check_scope)
    monkeypatch.setattr("rag_repo.core.indexing.hybrid_search", unexpected_bootstrap)
    monkeypatch.setattr("rag_repo.core.indexing.hybrid_search_all", unexpected_bootstrap)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Search & answer mode").select("Iterative").run()
    ask(app)
    assert not app.exception
    assert any("retrieval deadline" in item.value for item in app.text)


def test_previous_answer_is_marked_after_non_iterative_failure(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)

    def failed(*_args, **_kwargs):
        raise RuntimeError("semantic failure")

    monkeypatch.setattr("rag_repo.core.indexing.search", failed)
    ask(app)
    app.run()
    assert any("Previous answer; the latest request failed" in w.value for w in app.warning)
    assert any("Answer request failed." in item.value for item in app.text)
    start_new_chat(app)
    assert not any("Failed request scope:" in item.value for item in app.caption)
    assert not any("Failed request timing:" in item.value for item in app.caption)


def test_first_failed_search_remains_visible_after_rerun(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    def failed(*_args, **_kwargs):
        raise RuntimeError("first search failure")

    monkeypatch.setattr("rag_repo.core.indexing.search", failed)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    assert sum("Could not answer" in item.value for item in app.error) == 1
    app.run()
    assert sum("Could not answer" in item.value for item in app.error) == 1
    assert any("Answer request failed." in item.value for item in app.text)
    assert any("Retrieval:" in item.value for item in app.caption)


def test_failed_search_scope_and_timing_remain_identified_after_scope_change(
    tmp_path, monkeypatch, fake_embeddings
):
    configure_multiple(monkeypatch, tmp_path, fake_embeddings)

    def failed(*_args, **_kwargs):
        raise RuntimeError("scope failure")

    monkeypatch.setattr("rag_repo.core.indexing.search", failed)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(app, "Repository").select("alpha").run()
    ask(app)
    selectbox(app, "Repository").select("beta").run()
    assert any("Failed request scope: alpha" in item.value for item in app.caption)
    assert any("Failed request timing:" in item.value for item in app.caption)
    assert any("Answer request failed." in item.value for item in app.text)


def test_stale_index_replaces_previous_failure_reason(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", model_ready)
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)
    monkeypatch.setattr("rag_repo.core.retrieval.answer_question", lambda *args: "Answer [1]")
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    ask(app)
    app.session_state["last_search_failure"] = "older failure"
    (repository / "README.md").write_text("Changed content", encoding="utf-8")
    app.run()
    assert button(app, "Ask").disabled
    assert any("Repository files changed" in item.value for item in app.warning)
    assert not any("older failure" in item.value for item in app.text)
    button(app, "Build / refresh index").click().run()
    assert not button(app, "Ask").disabled
    assert any("Index ready" in item.value for item in app.markdown)


def test_empty_installed_model_list_disables_asking(
    repository, tmp_path, monkeypatch, fake_embeddings
):
    configure_app(monkeypatch, repository, tmp_path)
    monkeypatch.setattr("urllib.request.urlopen", lambda *args, **kwargs: model_list())
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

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
    monkeypatch.setattr("rag_repo.core.indexing.create_embeddings", lambda _: fake_embeddings)

    first = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    second = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    selectbox(first, "Answer model").select("qwen2.5-coder:latest").run()

    assert not first.exception and not second.exception
    assert selectbox(first, "Answer model").value == "qwen2.5-coder:latest"
    assert selectbox(second, "Answer model").value == "phi4"


def test_app_pins_generation_during_size_and_load(tmp_path, monkeypatch, fake_embeddings):
    repositories = configure_multiple(monkeypatch, tmp_path, fake_embeddings)
    from rag_repo.core.indexing import index_generation, index_storage_size, load_index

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

    monkeypatch.setattr("rag_repo.core.indexing.index_storage_size", switch_after_size)
    monkeypatch.setattr("rag_repo.core.indexing.load_index", track_load)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception


class FakeAPIClient:
    answer_state = "success"
    cancelled = False

    def __init__(self, *args, **kwargs):
        self.answer_state = type(self).answer_state
        self.cancelled = type(self).cancelled

    def ensure_session(self):
        return {"session_id": "session-one"}

    def repositories(self):
        return {
            "repositories": [
                {
                    "id": "a" * 64,
                    "label": "Repository One",
                    "available": True,
                    "index": {
                        "state": "ready",
                        "current": True,
                        "generation": "generation-one",
                    },
                }
            ],
            "all": False,
        }

    def index_build_active(self):
        return False

    def index_build_status(self):
        return {"index_build_active": False, "progress": None}

    def index_snapshot_status(self):
        return {"a" * 64: "generation-one"}

    def models(self):
        return {
            "configured": ["phi4"],
            "installed": ["phi4"],
            "error": None,
            "allocations": {"phi4": {"allocation": "CPU 100%", "error": None}},
        }

    def recheck_models(self):
        return self.models()

    def load_model(self, model):
        return {"id": "model-job", "operation": "model-load", "state": "running", "progress": {}}

    def start_index_build(self, repository_id):
        return {"id": "index-job", "operation": "index-build", "state": "running", "progress": {}}

    def start_answer(self, **payload):
        return {
            "id": "answer-job",
            "operation": "answer",
            "state": "running",
            "progress": {"phase": "Retrieval", "elapsed": 0.0},
        }

    def job(self, job_id):
        if job_id == "answer-job":
            if type(self).cancelled:
                return {"id": job_id, "operation": "answer", "state": "cancelled", "progress": {}}
            if type(self).answer_state == "failure":
                return {
                    "id": job_id,
                    "operation": "answer",
                    "state": "failure",
                    "progress": {},
                    "error": {"code": "answer_failed", "message": "Deterministic answer failure."},
                }
            if type(self).answer_state == "success":
                return {
                    "id": job_id,
                    "operation": "answer",
                    "state": "success",
                    "progress": {},
                    "result": {
                        "attribution": {
                            "question": "How does the controller work?",
                            "model": "phi4",
                            "method": "Semantic",
                            "repository_scope": "Repository One",
                        },
                        "answer": "It uses MQTT and HTTP polling.",
                        "sources": [
                            {
                                "repository_id": "repository-one",
                                "repository": "Repository One",
                                "path": "README.md",
                                "start_line": 1,
                                "end_line": 1,
                                "excerpt": "MQTT telemetry and HTTP polling.",
                            }
                        ],
                        "details": {},
                        "evidence_numbers": [],
                        "incomplete_source_numbers": [],
                        "warnings": [],
                        "timings": {"total": 0.01},
                    },
                }
            return {
                "id": job_id,
                "operation": "answer",
                "state": "running",
                "progress": {"phase": "Retrieval", "elapsed": 0.25},
            }
        if job_id == "model-job":
            return {
                "id": job_id,
                "operation": "model-load",
                "state": "success",
                "progress": {},
                "result": {"model": "phi4"},
            }
        if job_id == "index-job":
            return {
                "id": job_id,
                "operation": "index-build",
                "state": "success",
                "progress": {},
                "result": {"repository_id": "repository-one", "generation": "generation-one"},
            }
        return {"id": job_id, "operation": "answer", "state": "running", "progress": {}}

    def cancel_job(self, job_id):
        type(self).cancelled = True
        return {"id": job_id, "operation": "answer", "state": "cancelling", "progress": {}}


def test_general_no_repository_label_collision_stays_repository_free(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    requests = []

    class CollisionClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["label"] = "No repository"
            return status

        def start_answer(self, **payload):
            requests.append(payload)
            return super().start_answer(**payload)

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", CollisionClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    app.text_area[0].set_value("A general question")
    button(app, "Ask").click().run()

    assert not app.exception
    assert requests[0]["repository_scope"] == "none"
    assert app.session_state["last_answer_generations"] == []


@pytest.mark.parametrize("has_generations", [True, False])
def test_general_collision_legacy_captured_answer_keeps_sources_and_freshness(
    monkeypatch, tmp_path, has_generations
):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["repository_status_attempted"] = True
    app.session_state["last_repository_status"] = FakeAPIClient().repositories()
    source = SimpleNamespace(
        repository="Agent (no repository)",
        identity="a" * 64,
        chunk=SimpleNamespace(path="README.md", start_line=1, end_line=1, text="Evidence"),
    )
    app.session_state["last_answer"] = (
        "Agent (no repository)",
        "Agent",
        "phi4",
        "Question",
        "Grounded answer [1]",
        [source],
    )
    if has_generations:
        app.session_state["last_answer_generations"] = [("a" * 64, "generation-one")]
    app.run()

    assert not app.exception
    assert any("scope is unknown" in item.value.lower() for item in app.warning)
    assert any(item.value == "Retrieved sources" for item in app.subheader)
    assert not any("not repository-grounded" in item.value for item in app.caption)


def test_general_collision_legacy_job_scope_change_cancels(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class RunningClient(FakeAPIClient):
        answer_state = "running"
        cancelled = False

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", RunningClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    app.session_state["repository_status_attempted"] = True
    app.session_state["last_repository_status"] = RunningClient().repositories()
    app.session_state["answer_job"] = {
        "api": True,
        "job_id": "answer-job",
        "scope": "Agent (no repository)",
        "generations": [("a" * 64, "generation-one")],
        "method": "Agent",
        "model": "phi4",
        "question": "Question",
        "cancelled": False,
    }
    app.run()

    assert not app.exception
    assert RunningClient.cancelled
    assert "answer_job" not in app.session_state


@pytest.mark.parametrize("label", ["No repository", "Agent (no repository)"])
def test_general_collision_selection_captures_id_and_sources(monkeypatch, tmp_path, label):
    configure_api_mode(monkeypatch, tmp_path)
    requests = []

    class CollisionClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0].update(id=label, label=label)
            return status

        def start_answer(self, **payload):
            requests.append(payload)
            return super().start_answer(**payload)

        def job(self, job_id):
            job = super().job(job_id)
            if job.get("result"):
                job["result"]["sources"][0]["repository_id"] = label
                job["result"]["sources"][0]["repository"] = label
            return job

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", CollisionClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", label)).run()
    app.text_area[0].set_value("Question")
    button(app, "Ask").click().run()

    assert not app.exception
    assert requests[0]["repository_scope"] == label
    assert any(item.value == "Retrieved sources" for item in app.subheader)
    markdown_label = label.replace("(", r"\(").replace(")", r"\)")
    assert any(markdown_label in item.label and "README.md" in item.label for item in app.expander)
    assert not any("not repository-grounded" in item.value for item in app.caption)

    selectbox(app, "Repository").select(("none",)).run()
    assert any("freshness could not be confirmed" in item.value.lower() for item in app.warning)
    assert any(item.value == "Retrieved sources" for item in app.subheader)


def test_general_duplicate_formatted_labels_remain_selectable_by_id(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class DuplicateLabelsClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            first = status["repositories"][0]
            first.update(id="No repository", label="No repository")
            status["repositories"].append(
                {
                    **first,
                    "id": "No repository (repository)",
                    "label": "No repository (repository)",
                }
            )
            return status

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", DuplicateLabelsClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    context = selectbox(app, "Repository")
    assert len(context.options) == len(set(context.options)) == 4
    for repository_id in ("No repository", "No repository (repository)"):
        context.select(("repository", repository_id)).run()
        assert selectbox(app, "Repository").value == ("repository", repository_id)
        context = selectbox(app, "Repository")
    context.select(("none",)).run()
    assert selectbox(app, "Repository").value == ("none",)


def test_general_colliding_labels_do_not_change_identity_when_discovery_reorders(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)

    class ReorderedClient(FakeAPIClient):
        reverse = False

        def repositories(self):
            status = super().repositories()
            first = status["repositories"][0]
            first.update(id="one", label="No repository")
            status["repositories"].append(
                {**first, "id": "two", "label": "No repository (repository)"}
            )
            if type(self).reverse:
                status["repositories"].reverse()
            return status

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ReorderedClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", "one")).run()
    before = selectbox(app, "Repository").options
    ReorderedClient.reverse = True
    app.run()

    assert not app.exception
    assert selectbox(app, "Repository").value == ("repository", "one")
    assert set(selectbox(app, "Repository").options) == set(before)


def test_legacy_general_label_does_not_authorize_an_opaque_repository_id(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class CollisionClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0].update(id="Old label", label="Another repository")
            return status

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", CollisionClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["agent_context_selection"] = "Old label"
    app.run()
    assert not app.exception
    assert button(app, "Ask").disabled
    assert any("selected Agent repository is unavailable" in item.value for item in app.error)


def test_legacy_no_repository_label_collision_requires_explicit_selection(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class CollisionClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["label"] = "No repository"
            return status

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", CollisionClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["agent_context_selection"] = "No repository"
    app.session_state["last_repository_status"] = CollisionClient().repositories()
    app.run()
    assert not app.exception
    assert button(app, "Ask").disabled
    selectbox(app, "Repository").select(("none",)).run()
    assert not button(app, "Ask").disabled


def test_legacy_general_answer_without_scope_evidence_is_not_called_ungrounded(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["last_answer"] = (
        "Agent (no repository)",
        "Agent",
        "phi4",
        "Question",
        "Answer",
        [],
    )
    app.session_state["last_agent_output_details"] = {"activity": []}
    app.run()
    assert not app.exception
    assert any("scope is unknown" in item.value for item in app.warning)
    assert any("repository scope could not be confirmed" in item.value for item in app.caption)
    assert not any("not repository-grounded" in item.value for item in app.caption)
    assert any("Unknown repository scope" in item.value for item in app.text)


def test_failed_scoped_general_collision_retains_partial_attribution(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class FailedClient(FakeAPIClient):
        answer_state = "failure"

        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["label"] = "Agent (no repository)"
            return status

        def job(self, job_id):
            job = super().job(job_id)
            if job["state"] == "failure":
                job["progress"]["details"] = {"activity": []}
            return job

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FailedClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    app.text_area[0].set_value("Question")
    button(app, "Ask").click().run()
    selectbox(app, "Repository").select(("none",)).run()

    assert not app.exception
    assert any(
        f"Partial, unverified output for Repository · Agent (no repository) · "
        f"[id: {'a' * 64}]" in "".join(inspect_markdown(item.value).text)
        for item in app.caption
    )


def test_agent_repository_attribution_uses_stable_ids_and_escaped_labels(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    label = "Project\u200b \u202e"

    class RelabeledClient(FakeAPIClient):
        relabeled = False

        def repositories(self):
            status = super().repositories()
            first = status["repositories"][0]
            first.update(id="one", label="Changed one" if type(self).relabeled else label)
            second = {
                **first,
                "id": "two",
                "label": "Changed two" if type(self).relabeled else label,
            }
            status["repositories"] = [second, first] if type(self).relabeled else [first, second]
            return status

        def job(self, job_id):
            result = super().job(job_id)
            if result.get("result"):
                result["result"]["sources"][0].update(repository_id="one", repository=label)
            return result

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", RelabeledClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    context = selectbox(app, "Repository")
    assert "Agent scope: No repository" in context.options
    assert not any("id: none" in option for option in context.options)
    assert any("id: one" in option for option in context.options)
    assert any("id: two" in option for option in context.options)
    assert all("\u200b" not in option and "\u202e" not in option for option in context.options)
    assert any(r"\u200b" in option and r"\u202e" in option for option in context.options)
    assert any(option.startswith("Repository · Project") for option in context.options)
    assert any(option.endswith("[id: one]") for option in context.options)

    context.select(("repository", "one")).run()
    app.text_area[0].set_value("Captured question")
    button(app, "Ask").click().run()
    captured_scope = app.session_state["last_answer"][0]
    assert "id: one" in captured_scope
    assert r"\u200b" in captured_scope and r"\u202e" in captured_scope
    assert captured_scope.startswith("Repository · Project")
    assert captured_scope.endswith("[id: one]")
    assert app.session_state["last_answer"][3] == "Captured question"
    source_heading = next(item.label for item in app.expander if "README.md" in item.label)
    assert "id: one" in source_heading
    assert r"\u200b" in source_heading and r"\u202e" in source_heading
    assert source_heading.startswith("[1] Repository · Project")
    assert (
        "".join(inspect_markdown(source_heading).text)
        .rstrip()
        .endswith("[id: one] · README.md · lines 1-1")
    )
    assert "\u200b" not in source_heading and "\u202e" not in source_heading
    assert any(
        "Timed request: phi4 · Agent · Repository · Project" in item.value
        and "[id: one]" in item.value
        for item in app.text
    )

    RelabeledClient.relabeled = True
    app.run()
    assert not app.exception
    assert selectbox(app, "Repository").value == ("repository", "one")
    assert app.session_state["last_answer"][0] == captured_scope
    assert any(captured_scope in item.value for item in app.text)
    source_heading = next(item.label for item in app.expander if "README.md" in item.label)
    assert "id: one" in source_heading
    assert r"\u200b" in source_heading and r"\u202e" in source_heading


@pytest.mark.parametrize("has_partial_details", [False, True])
def test_legacy_general_failure_without_typed_scope_is_marked_unknown(
    monkeypatch, tmp_path, has_partial_details
):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setenv("REPOSITORY_ROOT", str(tmp_path))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["latest_answer_attempt"] = "failed"
    app.session_state["last_search_failure"] = "Legacy failure."
    app.session_state["last_search_failure_scope"] = "No repository\u200b"
    app.session_state["last_search_failure_request"] = (
        "No repository\u200b",
        "Agent",
        "captured-model",
        "captured question",
    )
    app.session_state["last_question_timings"] = {"Total": 1.0}
    app.session_state["last_question_timing_request"] = (
        "No repository\u200b",
        "Agent",
        "captured-model",
        "captured question",
    )
    if has_partial_details:
        app.session_state["last_failed_agent_output_details"] = {"activity": []}
        app.session_state["last_failed_agent_output_scope"] = "No repository\u200b"
    app.run()

    assert not app.exception
    assert any(
        "Failed request scope: Unknown repository scope" == item.value for item in app.caption
    )
    assert any(
        "Failed request: captured-model · Agent · Unknown repository scope · captured question"
        == item.value
        for item in app.text
    )
    assert any(
        "Timed request: captured-model · Agent · Unknown repository scope · captured question"
        == item.value
        for item in app.text
    )
    assert not any("Failed request scope: No repository" in item.value for item in app.caption)
    assert not any(
        "Failed request: captured-model · Agent · No repository" in item.value for item in app.text
    )


@pytest.mark.parametrize("label", ["No repository", "Agent (no repository)"])
@pytest.mark.parametrize("outcome", ["success", "failure", "running"])
def test_reserved_agent_repository_labels_are_explicit_everywhere(
    monkeypatch, tmp_path, label, outcome
):
    configure_api_mode(monkeypatch, tmp_path)

    class ReservedClient(FakeAPIClient):
        answer_state = outcome

        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["label"] = label
            return status

        def job(self, job_id):
            result = super().job(job_id)
            if result["state"] == "success":
                result["result"]["sources"][0].update(repository_id="a" * 64, repository=label)
                result["result"]["details"] = {"activity": []}
            elif result["state"] == "failure":
                result["progress"] = {"details": {"activity": []}, "timings": {"Total": 0.1}}
            elif result["state"] == "running":
                result["progress"]["details"] = {"activity": []}
            return result

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ReservedClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    explicit = f"Repository · {label} · [id: {'a' * 64}]"
    assert explicit in selectbox(app, "Repository").options
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    app.text_area[0].set_value("Question")
    button(app, "Ask").click().run()
    assert not app.exception
    if outcome == "success":
        assert any(explicit in item.value for item in app.text)
        assert any(explicit in "".join(inspect_markdown(item.value).text) for item in app.caption)
        assert any(
            explicit in "".join(inspect_markdown(item.label).text) and "README.md" in item.label
            for item in app.expander
        )
    elif outcome == "failure":
        assert any(explicit in "".join(inspect_markdown(item.value).text) for item in app.caption)
        assert any(explicit in item.value for item in app.text)
    else:
        assert any(explicit in "".join(inspect_markdown(item.value).text) for item in app.caption)


def test_general_duplicate_reserved_labels_keep_explicit_distinct_attribution(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)

    class DuplicateClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            first = status["repositories"][0]
            first["label"] = "Agent (no repository)"
            status["repositories"].append({**first, "id": "second"})
            return status

        def job(self, job_id):
            job = super().job(job_id)
            if job.get("result"):
                job["result"]["sources"][0].update(
                    repository_id="second", repository="Agent (no repository)"
                )
            return job

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", DuplicateClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    context = selectbox(app, "Repository")
    labels = [label for label in context.options if label.startswith("Repository · ")]
    assert len(labels) == len(set(labels)) == 2
    assert all(label.startswith("Repository · ") for label in labels)
    context.select(("repository", "second")).run()
    app.text_area[0].set_value("Question")
    button(app, "Ask").click().run()
    captured_label = app.session_state["last_answer"][0]
    assert captured_label in labels
    assert any(captured_label in item.value for item in app.text)
    assert any(
        "Agent (no repository)" in "".join(inspect_markdown(item.label).text)
        and "[id: second]" in "".join(inspect_markdown(item.label).text)
        for item in app.expander
    )


def test_completed_general_answer_warns_when_switching_to_another_ready_repository(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)

    class TwoRepositoriesClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"].append(
                {**status["repositories"][0], "id": "second", "label": "Second"}
            )
            return status

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", TwoRepositoriesClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    app.text_area[0].set_value("Question")
    button(app, "Ask").click().run()
    selectbox(app, "Repository").select(("repository", "second")).run()
    assert not app.exception
    assert any(
        "scope" in item.value.lower() and "changed" in item.value.lower() for item in app.warning
    )


def test_completed_general_no_repository_answer_warns_when_selecting_repository(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    app.text_area[0].set_value("Question")
    button(app, "Ask").click().run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    assert any(
        "scope" in item.value.lower() and "changed" in item.value.lower() for item in app.warning
    )


def test_legacy_running_agent_repository_job_disambiguates_partial_scope(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class RunningClient(FakeAPIClient):
        answer_state = "running"

        def job(self, job_id):
            job = super().job(job_id)
            job["progress"]["details"] = {"activity": []}
            if job.get("result"):
                job["result"]["timings"] = {"Total": 0.1}
            return job

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", RunningClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    app.session_state["answer_job"] = {
        "api": True,
        "job_id": "answer-job",
        "scope": "Agent (no repository)",
        "generations": [("a" * 64, "generation-one")],
        "method": "Agent",
        "model": "phi4",
        "question": "Question",
        "cancelled": False,
    }
    app.run()
    assert not app.exception
    assert app.session_state["answer_job"]["scope_key"] == ("repositories", ("a" * 64,))
    assert any(
        f"Partial, unverified output for Repository · Agent (no repository) · "
        f"[id: {'a' * 64}]" in "".join(inspect_markdown(item.value).text)
        for item in app.caption
    )
    RunningClient.answer_state = "success"
    app.run()
    assert not app.exception
    assert any(
        f"Timed request: phi4 · Agent · Repository · Agent (no repository) · "
        f"[id: {'a' * 64}] · Question" == item.value
        for item in app.text
    )


def test_unknown_legacy_general_answer_does_not_claim_repository_was_not_searched(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setenv("REPOSITORY_ROOT", str(tmp_path))
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["last_answer"] = (
        "Legacy scope",
        "Agent",
        "phi4",
        "Question",
        "Legacy answer.",
        [],
    )
    app.session_state["last_answer_generations"] = []
    app.run()

    assert not app.exception
    assert any("repository scope could not be confirmed" in item.value for item in app.caption)
    assert any(
        "Retrieved sources are unavailable; repository scope could not be confirmed." == item.value
        for item in app.caption
    )
    assert not any(
        "Agent mode did not search or inspect a repository" in item.value for item in app.caption
    )


def test_general_source_expander_escapes_untrusted_markdown_label_and_path(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    repository_label = (
        "Project [click](https://example.invalid) ![pixel](https://example.invalid/pixel.png) "
        "&#x202e;"
    )
    source_path = (
        "docs/[guide](https://example.invalid) ![image](https://example.invalid/image.png)"
        "&#x202e;.md"
    )

    class MaliciousSourceClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["label"] = repository_label
            return status

        def job(self, job_id):
            job = super().job(job_id)
            if job.get("result"):
                job["result"]["sources"][0].update(
                    repository_id="a" * 64,
                    repository=repository_label,
                    path=source_path,
                )
            return job

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", MaliciousSourceClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    app.text_area[0].set_value("Question")
    button(app, "Ask").click().run()

    assert not app.exception
    source_heading = next(item.label for item in app.expander if "lines 1-1" in item.label)
    assert r"\[click\]\(https://example.invalid\)" in source_heading
    assert r"\!\[pixel\]\(" in source_heading
    assert r"\[guide\]\(https://example.invalid\)" in source_heading
    assert r"\!\[image\]\(" in source_heading
    assert "".join(inspect_markdown(source_heading).text).count(f"[id: {'a' * 64}]") == 1
    assert "lines 1-1" in source_heading
    assert "[click](https://example.invalid)" not in source_heading
    assert "![image](https://example.invalid/image.png)" not in source_heading
    markdown_attributions = [
        item.value
        for item in (*app.caption, *app.warning, *app.info, *app.success)
        if "Project" in item.value
    ]
    assert markdown_attributions
    for rendered in (*markdown_attributions, source_heading):
        parsed = inspect_markdown(rendered)
        assert "a" not in parsed.tags
        assert "img" not in parsed.tags
        assert "\u202e" not in "".join(parsed.text)
        assert "&#x202e;" in "".join(parsed.text)


@pytest.mark.parametrize("index_state", ["missing", "stale"])
def test_general_missing_or_stale_index_notice_uses_stable_repository_display(
    monkeypatch, tmp_path, index_state
):
    configure_api_mode(monkeypatch, tmp_path)

    class IndexStateClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["index"]["state"] = index_state
            return status

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", IndexStateClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()

    expected = f"Repository · Repository One · [id: {'a' * 64}]"
    notices = app.info if index_state == "missing" else app.warning
    assert any(expected in item.value for item in notices)


def test_general_index_status_preserves_raw_wrapper_shaped_repository_name(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    raw_label = f"Repository · Original · [id: {'a' * 64}]"

    class WrappedLabelClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["label"] = raw_label
            status["repositories"][0]["index"]["state"] = "missing"
            return status

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", WrappedLabelClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    expected = f"Repository · {raw_label} · [id: {'a' * 64}]"
    assert any(
        expected in "".join(inspect_markdown(item.value).text)
        for item in app.info
        if "Index not built" in item.value
    )


def test_removed_repository_notice_includes_id_in_repository_mode(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "removed-id": {"pending_index_build_request": True, "repository_label": "Duplicated"}
    }
    app.run()
    assert any("removed-id" in item.value and "Duplicated" in item.value for item in app.warning)


def test_queued_refresh_busy_caption_escapes_repository_markdown(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    malicious_label = "repo [link](https://example.invalid) ![image](https://example.invalid/x)"

    class BusyIndexClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["label"] = malicious_label
            return status

        def start_index_build(self, repository_id):
            raise APIClientError("Busy", code="busy")

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", BusyIndexClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {
            "waiting_for_index_build": True,
            "pending_index_build_request": True,
            "repository_label": malicious_label,
        }
    }
    app.run()
    caption = next(item.value for item in app.caption if "Another build started" in item.value)
    parsed = inspect_markdown(caption)
    assert "a" not in parsed.tags and "img" not in parsed.tags


@pytest.mark.parametrize("prior_scope", ["Repository One", "Agent (no repository)", None])
def test_legacy_failed_general_partial_scope_is_never_assumed_no_repository(
    monkeypatch, tmp_path, prior_scope
):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["last_failed_agent_output_details"] = {"activity": []}
    app.session_state["last_failed_agent_output_scope"] = prior_scope
    app.session_state["last_search_failure"] = "Failed"
    app.session_state["last_search_failure_request"] = (prior_scope, "Agent", "phi4", "Question")
    app.session_state["last_question_timings"] = {"Total": 0.1}
    app.session_state["last_question_timing_request"] = (
        prior_scope,
        "Agent",
        "phi4",
        "Question",
    )
    if prior_scope is not None:
        app.session_state["last_search_failure_scope"] = prior_scope
    app.run()
    assert not app.exception
    assert any(
        "scope" in item.value.lower() and "confirm" in item.value.lower() for item in app.warning
    )
    assert any(
        "scope" in item.value.lower() and "confirm" in item.value.lower() for item in app.caption
    )
    assert not any("not repository-grounded" in item.value for item in app.caption)
    if prior_scope == "Agent (no repository)":
        assert not any(prior_scope in item.value for item in app.caption)
        assert not any(prior_scope in item.value for item in app.text)


@pytest.mark.parametrize("change", ["selection", "generation"])
def test_general_collision_cancels_on_scope_or_generation_change(monkeypatch, tmp_path, change):
    configure_api_mode(monkeypatch, tmp_path)

    class CollisionClient(FakeAPIClient):
        answer_state = "running"
        cancelled = False
        generation = "generation-one"

        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["label"] = "Agent (no repository)"
            status["repositories"][0]["index"]["generation"] = type(self).generation
            return status

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", CollisionClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    selectbox(app, "Repository").select(("repository", "a" * 64)).run()
    app.text_area[0].set_value("Question")
    button(app, "Ask").click().run()
    assert not CollisionClient.cancelled
    if change == "selection":
        selectbox(app, "Repository").select(("none",)).run()
    else:
        CollisionClient.generation = "generation-two"
        app.run()

    assert not app.exception
    assert CollisionClient.cancelled
    assert "answer_job" not in app.session_state


def configure_api_mode(monkeypatch, tmp_path):
    monkeypatch.setenv("RAG_API_URL", "http://api:8000")
    monkeypatch.setenv("RAG_API_CLIENT_TOKEN", "test-token")
    monkeypatch.delenv("RAG_API_TOKEN_FILE", raising=False)
    monkeypatch.setenv("INDEX_DIR", str(tmp_path / "index"))
    configure_chat_history_path(monkeypatch, tmp_path)
    monkeypatch.setenv("OLLAMA_MODEL", "phi4")
    monkeypatch.setenv("OLLAMA_MODELS", "phi4")


@pytest.mark.parametrize("method", ["Semantic", "Agent"])
@pytest.mark.parametrize("state", ["running", "cancelling", None])
@pytest.mark.parametrize("model_available", [True, False])
def test_global_index_progress_is_visible_and_repository_selector_is_locked(
    monkeypatch, tmp_path, method, state, model_available
):
    configure_api_mode(monkeypatch, tmp_path)

    class ActiveIndexAPIClient(FakeAPIClient):
        def repositories(self):
            first = super().repositories()["repositories"][0]
            second = {
                "id": "b" * 64,
                "label": "Managed - Repository Two",
                "available": True,
                "index": {
                    "state": "ready",
                    "current": True,
                    "generation": "generation-two",
                },
            }
            return {
                "repositories": [first, second],
                "all": True,
                "index_build_active": True,
            }

        def index_build_active(self):
            return True

        def index_build_status(self):
            return {
                "index_build_active": True,
                "progress": None
                if state is None
                else {
                    "state": state,
                    "repository_label": "Managed - Repository Two",
                    "phase": "Embedding",
                    "completed": 3,
                    "total": 8,
                    "elapsed": 2.5,
                },
            }

        def index_snapshot_status(self):
            return {"a" * 64: "generation-one", "b" * 64: "generation-two"}

        def models(self):
            result = super().models()
            if not model_available:
                result["installed"] = []
            return result

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ActiveIndexAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = method
    app.session_state["last_repository_status"] = ActiveIndexAPIClient().repositories()
    app.run()

    assert not app.exception
    notice = "Index cancellation requested" if state == "cancelling" else "Indexing in progress"
    expected = [f"{notice}. See the sidebar for details."]
    if not model_available:
        expected.append(
            "Ask is unavailable until the model is ready. Select an installed model in the "
            "composer or recheck model availability in the sidebar."
        )
    assert [item.value for item in app.main.info] == expected
    assert not app.main.progress
    assert not any(item.label == "Cancel index build" for item in app.button)
    if state is not None:
        assert app.sidebar.progress
        assert any(
            "Managed - Repository Two" in item.value
            and "Embedding 3/8" in item.value
            and "2.5s" in item.value
            for item in app.sidebar.caption
        )
    else:
        assert any(
            "detailed progress is not available" in item.value for item in app.sidebar.caption
        )
    repository_selector = selectbox(app, "Repository")
    assert repository_selector.disabled
    assert not repository_selector.proto.accept_new_options


def test_owned_sidebar_progress_does_not_use_another_jobs_global_progress(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class DifferentGlobalJobClient(FakeAPIClient):
        def index_build_active(self):
            return True

        def index_build_status(self):
            return {
                "index_build_active": True,
                "progress": {
                    "state": "running",
                    "repository_label": "Another repository",
                    "phase": "Embedding",
                    "completed": 3,
                    "total": 8,
                    "elapsed": 2.5,
                },
            }

        def job(self, job_id):
            return {
                "id": job_id,
                "operation": "index-build",
                "state": "running",
                "progress": {"phase": "Scanning", "completed": 1, "total": 4},
            }

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", DifferentGlobalJobClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "owned-job", "repository_label": "Repository One"}
    }
    app.run()
    assert not app.exception
    assert [item.proto.text for item in app.sidebar.progress] == ["Scanning 1/4"]
    assert not app.main.progress


def test_persistent_index_status_failure_is_not_duplicated_in_main(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)

    class UnavailableIndexAPIClient(FakeAPIClient):
        def index_build_status(self):
            raise APIClientError("Index status unavailable.", code="unavailable")

        def index_build_active(self):
            return self.index_build_status()["index_build_active"]

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", UnavailableIndexAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["last_repository_status"] = UnavailableIndexAPIClient().repositories()
    app.run()
    assert any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )
    assert not any(
        "Could not refresh index-build progress" in item.value for item in app.main.caption
    )
    assert not any(
        "Could not check the active index build" in item.value for item in app.main.caption
    )
    assert any("index-build status is unavailable" in item.value.lower() for item in app.main.info)
    assert not any("index build is running" in item.value.lower() for item in app.main.info)


def test_empty_index_status_error_still_locks_controls(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)

    class EmptyErrorClient(FakeAPIClient):
        def index_build_status(self):
            raise APIClientError("", code="unavailable")

        def index_build_active(self):
            return self.index_build_status()["index_build_active"]

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", EmptyErrorClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )
    assert button(app, "Build / refresh index").disabled
    assert button(app, "Ask").disabled


def test_index_status_recovery_clears_sidebar_warning_when_build_active(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class RecoveringIndexAPIClient(FakeAPIClient):
        def index_build_status(self):
            calls.append(1)
            if len(calls) == 1:
                raise APIClientError("Index status unavailable.", code="unavailable")
            return {"index_build_active": True, "progress": None}

        def index_build_active(self):
            return self.index_build_status()["index_build_active"]

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", RecoveringIndexAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["search_method"] = "Agent"
    app.run()
    assert len(calls) >= 3
    assert not any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )


def test_alternating_index_status_failure_does_not_loop_app_reruns(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class AlternatingIndexAPIClient(FakeAPIClient):
        def index_build_status(self):
            calls.append(1)
            if len(calls) > 10:
                raise AssertionError("Unbounded app reruns")
            if len(calls) % 2:
                raise APIClientError("Index status unavailable.", code="unavailable")
            return {"index_build_active": True, "progress": None}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", AlternatingIndexAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["search_method"] = "Agent"
    app.run()
    assert not app.exception
    assert len(calls) <= 4
    assert not any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )


def test_slot_status_recovery_does_not_loop_when_other_polls_fail(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class SlotRecoveryClient(FakeAPIClient):
        def index_build_status(self):
            calls.append(1)
            if len(calls) > 12:
                raise AssertionError("Unbounded app reruns")
            if len(calls) % 3:
                raise APIClientError("Index status unavailable.", code="unavailable")
            return {"index_build_active": False, "progress": None}

        def index_build_active(self):
            return self.index_build_status()["index_build_active"]

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", SlotRecoveryClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["last_repository_status"] = SlotRecoveryClient().repositories()
    app.run()
    assert not app.exception
    assert len(calls) <= 6


def test_status_transition_does_not_loop_on_error_inactive_active(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class ChangingIndexAPIClient(FakeAPIClient):
        def index_build_status(self):
            calls.append(1)
            if len(calls) > 12:
                raise AssertionError("Unbounded app reruns")
            phase = len(calls) % 3
            if phase == 1:
                raise APIClientError("Index status unavailable.", code="unavailable")
            return {"index_build_active": phase == 0, "progress": None}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ChangingIndexAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["search_method"] = "Agent"
    app.run()
    assert not app.exception
    assert len(calls) <= 6


def test_status_outage_after_recovery_restores_safe_lock(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class BriefRecoveryClient(FakeAPIClient):
        def index_build_status(self):
            calls.append(1)
            if len(calls) == 3:
                return {"index_build_active": False, "progress": None}
            raise APIClientError("Index status unavailable.", code="unavailable")

        def index_build_active(self):
            return self.index_build_status()["index_build_active"]

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", BriefRecoveryClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=30)
    app.session_state["last_repository_status"] = BriefRecoveryClient().repositories()
    app.run()
    assert not app.exception
    assert any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )
    assert selectbox(app, "Repository").disabled


def test_retained_index_job_does_not_claim_running_without_job_status(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)

    class UnavailableJobClient(FakeAPIClient):
        def job(self, job_id):
            raise APIClientError("Job status unavailable.", code="unavailable")

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", UnavailableJobClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()

    assert not app.exception
    assert any("status is unconfirmed" in item.value for item in app.sidebar.warning)
    assert not any("index build is running" in item.value.lower() for item in app.sidebar.info)
    assert not any("index build is running" in item.value.lower() for item in app.main.info)
    assert not button(app, "Cancel index build").disabled
    assert button(app, "Build / refresh index").disabled


def test_general_can_choose_no_repository_during_index_status_outage(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)

    class UnavailableIndexClient(FakeAPIClient):
        def index_build_status(self):
            raise APIClientError("Index status unavailable.", code="unavailable")

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", UnavailableIndexClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["agent_context_selection"] = ("repository", "a" * 64)
    app.run()
    context = selectbox(app, "Repository")
    assert not context.disabled
    assert button(app, "Ask").disabled
    context.select(("none",)).run()
    assert not button(app, "Ask").disabled


def test_repository_free_general_reconciles_owned_completed_index_job(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class CompletedIndexClient(FakeAPIClient):
        def repositories(self):
            raise AssertionError("Idle Agent must not synchronously rediscover repositories.")

        def job(self, job_id):
            return {"id": job_id, "operation": "index-build", "state": "success", "progress": {}}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", CompletedIndexClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["agent_context_selection"] = "No repository"
    app.session_state["repository_status_attempted"] = True
    app.session_state["last_repository_status"] = FakeAPIClient().repositories()
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()
    assert not app.exception
    assert "api_index_job" not in app.session_state["repository_index_states"]["a" * 64]
    assert not button(app, "Ask").disabled


@pytest.mark.parametrize("initial_outcome", ["empty", "error"])
def test_repository_free_general_can_retry_repository_discovery(
    monkeypatch, tmp_path, initial_outcome
):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)

    class RecoveringRepositoryClient(FakeAPIClient):
        calls = 0

        def repositories(self):
            type(self).calls += 1
            if type(self).calls == 1:
                if initial_outcome == "empty":
                    return {"repositories": [], "all": False}
                raise APIClientError("Repository discovery unavailable.", code="unavailable")
            return super().repositories()

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", RecoveringRepositoryClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    assert not app.exception
    assert selectbox(app, "Repository").options == ["Agent scope: No repository"]

    button(app, "Refresh repository list").click().run()

    assert not app.exception
    assert RecoveringRepositoryClient.calls == 2
    assert any(
        "Repository One" in option and f"id: {'a' * 64}" in option
        for option in selectbox(app, "Repository").options
    )


def test_repository_free_general_marks_cached_repository_answer_freshness_unconfirmed(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["repository_status_attempted"] = True
    app.session_state["last_repository_status"] = FakeAPIClient().repositories()
    app.session_state["last_answer"] = (
        "Repository One",
        "Agent",
        "phi4",
        "Previous repository question",
        "Previous repository answer",
        [],
    )
    app.session_state["last_answer_generations"] = [("a" * 64, "generation-one")]
    app.run()

    assert not app.exception
    assert any("scope is unknown" in item.value.lower() for item in app.warning)


def test_repository_free_general_starts_queued_refresh_without_discovery(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class QueuedRefreshClient(FakeAPIClient):
        def repositories(self):
            raise AssertionError("Queued refresh must not block on repository discovery.")

        def start_index_build(self, repository_id):
            assert repository_id == "a" * 64
            return {
                "id": "queued-index-job",
                "operation": "index-build",
                "state": "running",
                "progress": {},
            }

        def job(self, job_id):
            return {"id": job_id, "operation": "index-build", "state": "running", "progress": {}}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", QueuedRefreshClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app._manual_index_build = True
    app.session_state["search_method"] = "Agent"
    app.session_state["repository_status_attempted"] = True
    app.session_state["last_repository_status"] = FakeAPIClient().repositories()
    app.session_state["repository_index_states"] = {
        "a" * 64: {
            "waiting_for_index_build": True,
            "pending_index_build_request": True,
            "repository_label": "Repository One",
        }
    }

    app.run()

    assert not app.exception
    state = app.session_state["repository_index_states"]["a" * 64]
    assert state["api_index_job"] == "queued-index-job"
    assert not state.get("pending_index_build_request")
    assert not button(app, "Ask").disabled


def test_queued_refresh_retries_failed_discovery_from_fragment(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    unavailable = [True]

    class RecoveringClient(FakeAPIClient):
        def repositories(self):
            if unavailable[0]:
                raise OSError("discovery unavailable")
            return super().repositories()

        def job(self, job_id):
            return {"id": job_id, "operation": "index-build", "state": "running", "progress": {}}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", RecoveringClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app._manual_index_build = True
    app.session_state["last_repository_status"] = FakeAPIClient().repositories()
    app.session_state["repository_index_states"] = {
        "a" * 64: {
            "waiting_for_index_build": True,
            "pending_index_build_request": True,
            "repository_label": "Repository One",
        }
    }
    app.run()
    state = app.session_state["repository_index_states"]["a" * 64]
    assert state.get("pending_index_build_request")
    unavailable[0] = False
    app.session_state["repository_status_recovery_rerun_at"] = 0.0
    fragments = [
        message.auto_rerun.fragment_id
        for message in app._last_run_msgs
        if message.HasField("auto_rerun") and message.auto_rerun.interval == 1.0
    ]
    for fragment in fragments:
        app._run(fragment_id=fragment)
        if state.get("api_index_job"):
            break
    assert not app.exception
    assert state.get("api_index_job") == "index-job"
    assert not state.get("pending_index_build_request")


def test_queued_refresh_start_failure_does_not_reuse_previous_skips(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)

    class FailedStartClient(FakeAPIClient):
        def start_index_build(self, repository_id):
            raise APIClientError("refresh start failed")

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FailedStartClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {
            "waiting_for_index_build": True,
            "pending_index_build_request": True,
            "repository_label": "Repository One",
            "last_scan_skipped": ["old-build-file.md"],
        }
    }
    app.run()
    assert not app.exception
    assert any("refresh start failed" in item.value for item in app.error)
    assert not any("old-build-file.md" in item.value for item in app.text)


def test_repository_free_general_explains_pending_discovery_recovery(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["repository_status_attempted"] = True
    app.session_state["last_repository_status"] = FakeAPIClient().repositories()
    app.session_state["last_repository_status_error"] = "discovery unavailable"
    app.session_state["repository_index_states"] = {
        "a" * 64: {
            "waiting_for_index_build": True,
            "pending_index_build_request": True,
            "repository_label": "Repository One",
        }
    }
    app.run()
    assert any("Refresh repository list" in item.value for item in app.caption)


@pytest.mark.parametrize("outcome", ["failure", "cancelled"])
def test_index_job_without_skips_does_not_reuse_previous_build_skips(
    monkeypatch, tmp_path, outcome
):
    configure_api_mode(monkeypatch, tmp_path)

    class FailedIndexClient(FakeAPIClient):
        def job(self, job_id):
            return {"id": job_id, "operation": "index-build", "state": outcome, "progress": {}}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FailedIndexClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {
            "api_index_job": "index-job",
            "repository_label": "Repository One",
            "last_scan_skipped": ["old-build-file.md"],
        }
    }
    app.run()
    assert not app.exception
    assert not any("old-build-file.md" in item.value for item in app.text)


def test_cancelled_index_job_labels_skips_without_calling_it_failed(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class CancelledIndexClient(FakeAPIClient):
        def job(self, job_id):
            return {
                "id": job_id,
                "operation": "index-build",
                "state": "cancelled",
                "progress": {"skipped": ["cancelled-file.md"]},
            }

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", CancelledIndexClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()
    assert any(item.label == "Files skipped during this build" for item in app.expander)
    assert any("cancelled-file.md" in item.value for item in app.text)


def test_repository_free_general_does_not_poll_index_snapshots_for_owned_job(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)

    class ActiveIndexClient(FakeAPIClient):
        def index_build_status(self):
            return {"index_build_active": True, "progress": None}

        def index_build_active(self):
            return True

        def index_snapshot_status(self):
            pytest.fail("Repository-free Agent must not block on index snapshot discovery")

        def job(self, job_id):
            return {"id": job_id, "operation": "index-build", "state": "running", "progress": {}}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ActiveIndexClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["agent_context_selection"] = "No repository"
    app.session_state["repository_status_attempted"] = True
    app.session_state["last_repository_status"] = ActiveIndexClient().repositories()
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()
    assert not app.exception


@pytest.mark.parametrize(("method", "expected_poll"), [("Agent", False), ("Semantic", True)])
def test_idle_snapshot_watcher_respects_repository_scope(
    monkeypatch, tmp_path, method, expected_poll
):
    configure_api_mode(monkeypatch, tmp_path)
    polls = []

    class IdleIndexClient(FakeAPIClient):
        def index_snapshot_status(self):
            polls.append(1)
            return super().index_snapshot_status()

        def job(self, job_id):
            return {"id": job_id, "operation": "index-build", "state": "running", "progress": {}}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", IdleIndexClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = method
    app.session_state["agent_context_selection"] = "No repository"
    app.session_state["repository_status_attempted"] = True
    app.session_state["last_repository_status"] = IdleIndexClient().repositories()
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()
    assert not app.exception
    app.session_state["api_index_snapshot_checked_at"] = 0.0
    fragments = [
        message.auto_rerun.fragment_id
        for message in app._last_run_msgs
        if message.HasField("auto_rerun")
    ]
    for fragment in fragments:
        app._run(fragment_id=fragment)
    assert bool(polls) is expected_poll


def test_index_job_poll_outage_clears_running_claim_without_rerun_loop(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class AlternatingJobClient(FakeAPIClient):
        def job(self, job_id):
            calls.append(1)
            if len(calls) > 8:
                raise AssertionError("Unbounded job status reruns")
            if len(calls) % 2 == 0:
                raise APIClientError("Job status unavailable.", code="unavailable")
            return {"id": job_id, "operation": "index-build", "state": "running", "progress": {}}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", AlternatingJobClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()

    assert not app.exception
    assert len(calls) <= 6
    assert any("status is unconfirmed" in item.value for item in app.sidebar.warning)
    assert not any("index build is running" in item.value.lower() for item in app.sidebar.info)
    assert not button(app, "Cancel index build").disabled


def test_job_status_retry_success_does_not_cause_unbounded_reruns(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class AlternatingJobClient(FakeAPIClient):
        def job(self, job_id):
            calls.append(1)
            if len(calls) > 8:
                raise AssertionError("Unbounded job status reruns")
            if len(calls) % 2:
                raise APIClientError("Job status unavailable.", code="unavailable")
            return {"id": job_id, "operation": "index-build", "state": "running", "progress": {}}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", AlternatingJobClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()

    assert not app.exception
    assert len(calls) <= 6
    assert any("status is unconfirmed" in item.value for item in app.sidebar.warning)
    assert not button(app, "Cancel index build").disabled


def test_job_status_retry_expired_clears_retained_job_without_rerun_loop(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class ExpiredJobClient(FakeAPIClient):
        def job(self, job_id):
            calls.append(1)
            if len(calls) > 8:
                raise AssertionError("Unbounded job status reruns")
            code = "unavailable" if len(calls) % 2 else "unknown_job"
            raise APIClientError("Job status unavailable.", code=code)

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", ExpiredJobClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()

    assert not app.exception
    state = app.session_state["repository_index_states"]["a" * 64]
    assert "api_index_job" not in state
    assert "termination is unconfirmed" in state["index_build_error"]


def test_index_job_fragment_recovers_from_status_outage(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    unavailable = [False]

    class MutableJobClient(FakeAPIClient):
        def job(self, job_id):
            if unavailable[0]:
                raise APIClientError("Job status unavailable.", code="unavailable")
            return {"id": job_id, "operation": "index-build", "state": "running", "progress": {}}

    def refresh_job_fragment(app):
        fragment_id = next(
            msg.auto_rerun.fragment_id
            for msg in app._last_run_msgs
            if msg.HasField("auto_rerun") and msg.auto_rerun.interval == 0.5
        )
        app._run(fragment_id=fragment_id)

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", MutableJobClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["repository_index_states"] = {
        "a" * 64: {"api_index_job": "index-job", "repository_label": "Repository One"}
    }
    app.run()
    assert any("Index build is running" in item.value for item in app.sidebar.info)

    unavailable[0] = True
    refresh_job_fragment(app)
    assert not app.exception
    assert any("status is unconfirmed" in item.value for item in app.sidebar.warning)
    assert not button(app, "Cancel index build").disabled

    unavailable[0] = False
    state = app.session_state["repository_index_states"]["a" * 64]
    state["index_job_unconfirmed_at"] -= 2
    app.run()
    assert not app.exception
    assert any("Index build is running" in item.value for item in app.sidebar.info)


def test_index_status_later_poll_failure_locks_actions(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class FailingAfterSuccessClient(FakeAPIClient):
        def index_build_status(self):
            calls.append(1)
            if len(calls) > 1:
                raise APIClientError("Index status unavailable.", code="unavailable")
            return {"index_build_active": False, "progress": None}

        def index_build_active(self):
            return self.index_build_status()["index_build_active"]

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FailingAfterSuccessClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["last_repository_status"] = FailingAfterSuccessClient().repositories()
    app.run()

    assert not app.exception
    assert any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )
    assert button(app, "Build / refresh index").disabled
    assert button(app, "Ask").disabled


def test_slot_poll_outage_reports_unknown_despite_previous_active_status(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)

    class UnavailableSlotClient(FakeAPIClient):
        def index_build_status(self):
            return {"index_build_active": True, "progress": None}

        def index_build_active(self):
            raise APIClientError("Slot status unavailable.", code="unavailable")

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", UnavailableSlotClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.run()

    assert not app.exception
    assert any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )
    assert button(app, "Build / refresh index").disabled


def test_inconsistent_slot_status_does_not_loop_or_start_missing_index(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    calls = []

    class InconsistentSlotClient(FakeAPIClient):
        def repositories(self):
            status = super().repositories()
            status["repositories"][0]["index"]["state"] = "missing"
            return status

        def index_build_status(self):
            calls.append(1)
            if len(calls) > 10:
                raise AssertionError("Unbounded index slot reruns")
            return {"index_build_active": True, "progress": None}

        def start_index_build(self, repository_id):
            pytest.fail("An unconfirmed slot must not start a build")

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", InconsistentSlotClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    assert len(calls) <= 4
    assert button(app, "Build / refresh index").disabled


def test_global_status_fragment_updates_lock_and_recovers_from_outage(monkeypatch, tmp_path):
    from rag_ui.api_client import APIClientError

    configure_api_mode(monkeypatch, tmp_path)
    current = {"active": False, "error": False}

    class MutableStatusClient(FakeAPIClient):
        def index_build_status(self):
            if current["error"]:
                raise APIClientError("Index status unavailable.", code="unavailable")
            return {"index_build_active": current["active"], "progress": None}

        def index_build_active(self):
            return self.index_build_status()["index_build_active"]

    def refresh_fragment(app):
        fragment_id = next(
            msg.auto_rerun.fragment_id for msg in app._last_run_msgs if msg.HasField("auto_rerun")
        )
        app._run(fragment_id=fragment_id)

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", MutableStatusClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.run()
    assert not selectbox(app, "Repository").disabled

    current["active"] = True
    refresh_fragment(app)
    assert not app.exception
    assert selectbox(app, "Repository").disabled

    current["active"] = False
    refresh_fragment(app)
    assert not app.exception
    assert not selectbox(app, "Repository").disabled

    current["error"] = True
    refresh_fragment(app)
    assert not app.exception
    assert not selectbox(app, "Repository").disabled
    assert any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )

    current["error"] = False
    error, timestamp = app.session_state["index_status_unknown"]
    app.session_state["index_status_unknown"] = (error, timestamp - 2)
    refresh_fragment(app)
    assert not app.exception
    assert not selectbox(app, "Repository").disabled
    assert not any(
        "Could not retrieve global index-build status" in item.value for item in app.sidebar.warning
    )


@pytest.mark.parametrize(
    ("active_states", "expected_disabled"),
    [
        ([False, True, True, True], True),
        ([True, False, False, False], False),
    ],
)
def test_global_index_status_transitions_update_repository_selector(
    monkeypatch, tmp_path, active_states, expected_disabled
):
    configure_api_mode(monkeypatch, tmp_path)
    status_calls = 0

    class TransitioningIndexAPIClient(FakeAPIClient):
        def repositories(self):
            first = super().repositories()["repositories"][0]
            second = {
                **first,
                "id": "b" * 64,
                "label": "Managed - Repository Two",
                "index": {**first["index"], "generation": "generation-two"},
            }
            return {"repositories": [first, second], "all": True, "index_build_active": False}

        def index_build_status(self):
            nonlocal status_calls
            active = active_states[min(status_calls, len(active_states) - 1)]
            status_calls += 1
            progress = (
                {
                    "state": "running",
                    "repository_label": "Managed - Repository Two",
                    "phase": "Embedding",
                    "completed": 1,
                    "total": 2,
                    "elapsed": 1.0,
                }
                if active
                else None
            )
            return {"index_build_active": active, "progress": progress}

        def index_snapshot_status(self):
            return {"a" * 64: "generation-one", "b" * 64: "generation-two"}

    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", TransitioningIndexAPIClient)
    app = AppTest.from_file(str(APP_PATH), default_timeout=15)
    app.session_state["search_method"] = "Agent"
    app.session_state["last_repository_status"] = TransitioningIndexAPIClient().repositories()
    app.run()

    assert not app.exception
    assert selectbox(app, "Repository").disabled is expected_disabled


def test_api_mode_answers_and_displays_citations(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    FakeAPIClient.answer_state = "success"
    FakeAPIClient.cancelled = False
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    assert not app.exception
    app.text_area[0].set_value("How does the controller work?")
    button(app, "Ask").click().run()
    assert app.session_state["last_answer"][4] == "It uses MQTT and HTTP polling."
    assert app.session_state["last_answer"][5][0].chunk.path == "README.md"


def test_api_mode_answer_failure_is_visible(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    FakeAPIClient.answer_state = "failure"
    FakeAPIClient.cancelled = False
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("How does the controller work?")
    button(app, "Ask").click().run()
    assert any("Deterministic answer failure." in item.value for item in app.text)


def test_api_mode_stop_cancels_answer(monkeypatch, tmp_path):
    configure_api_mode(monkeypatch, tmp_path)
    FakeAPIClient.answer_state = "running"
    FakeAPIClient.cancelled = False
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    app.text_area[0].set_value("How does the controller work?")
    button(app, "Ask").click().run()
    assert button(app, "Stop")
    button(app, "Stop").click().run()
    assert any("Cancellation requested" in item.value for item in app.info)


def test_modern_console_styles_keep_responsive_composer_and_accessible_submit(
    monkeypatch, tmp_path
):
    configure_api_mode(monkeypatch, tmp_path)
    monkeypatch.setattr("rag_ui.api_client.RAGAPIClient", FakeAPIClient)

    app = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
    rendered_markup = "\n".join(element.value for element in app.markdown)

    assert "--console-canvas:" in rendered_markup
    assert ".st-key-chat_composer" in rendered_markup
    assert ".st-key-chat_header" in rendered_markup
    assert '[data-testid="stLayoutWrapper"]:has(.st-key-chat_header)' in rendered_markup
    assert "position: sticky" in rendered_markup
    assert "@media (max-width: 767px)" in rendered_markup
    assert "flex: 0 0 144px !important" in rendered_markup
    assert '.st-key-chat_header [data-testid="stCaptionContainer"]' in rendered_markup
    assert ".st-key-mobile_history_hint" in rendered_markup
    assert any(item.value == "Chat" for item in app.title)
    assert sum(item.label == "New chat" for item in app.button) == 1
    chat_header = app.get_by_key("chat_header")
    assert sum(item.label == "New chat" for item in chat_header.button) == 1
    new_chat_button = button(app, "New chat")
    assert new_chat_button.proto.icon == ":material/add:"
    assert new_chat_button.help
    ask_button = button(app, "Ask")
    assert ask_button.help and "Ctrl+Enter" in ask_button.help
    assert ask_button.proto.shortcut == "ctrl+enter"
