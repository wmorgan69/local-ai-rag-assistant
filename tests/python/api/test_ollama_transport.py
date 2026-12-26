import asyncio
import json
import threading

import httpx
import pytest
from rag_repo.api import ollama_transport
from rag_repo.api.ollama_transport import (
    MAX_STREAM_BYTES,
    GenerationCancellation,
    GenerationCancelled,
    generate,
)
from rag_repo.core.retrieval import (
    EVIDENCE_EVALUATION_SCHEMA,
    EVIDENCE_EXPLANATION_SCHEMA,
    EVIDENCE_SELECTION_SCHEMA,
    INTENT_RESPONSE_SCHEMA,
    ITERATIVE_RESPONSE_SCHEMA,
    MAX_ANSWER_CHARS,
    MAX_ANSWER_TOKENS,
)


class FakeStream(httpx.AsyncByteStream):
    def __init__(self, chunks, *, wait=False):
        self.chunks = chunks
        self.wait = wait
        self.waiting = threading.Event()
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk
        if self.wait:
            self.waiting.set()
            await asyncio.Event().wait()

    async def aclose(self):
        self.closed = True


class FakeTransport(httpx.AsyncBaseTransport):
    def __init__(self, stream, *, wait_headers=False, status=200, metadata=None):
        self.stream = stream
        self.wait_headers = wait_headers
        self.status = status
        self.waiting = threading.Event()
        self.request = None
        self.closed = False
        self.metadata = metadata if metadata is not None else {"capabilities": ["completion"]}

    async def handle_async_request(self, request):
        if request.url.path.endswith("/api/show"):
            return httpx.Response(200, stream=FakeStream([json.dumps(self.metadata).encode()]))
        self.request = request
        self.waiting.set()
        if self.wait_headers:
            await asyncio.Event().wait()
        return httpx.Response(self.status, stream=self.stream)

    async def aclose(self):
        self.closed = True


def frame(content, done):
    return (json.dumps({"message": {"content": content}, "done": done}) + "\n").encode()


def run_in_thread(function):
    result = []

    def run():
        try:
            result.append(function())
        except BaseException as exc:
            result.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


def finish(thread, result):
    thread.join(3)
    assert not thread.is_alive(), "generation did not stop"
    assert len(result) == 1
    return result[0]


@pytest.mark.parametrize("structured", [False, True])
def test_generation_request_and_fragmented_response(structured):
    stream = FakeStream(
        [frame("hello ", False)[:9], frame("hello ", False)[9:], frame("世界", True)]
    )
    transport = FakeTransport(stream)
    cancellation = GenerationCancellation()
    assert (
        generate(
            "prompt",
            "model:tag",
            "http://ollama:11434/",
            cancellation,
            12,
            structured=structured,
            transport=transport,
        )
        == "hello 世界"
    )
    request = transport.request
    assert str(request.url) == "http://ollama:11434/api/chat"
    assert request.method == "POST"
    payload = json.loads(request.content)
    assert payload == {
        "model": "model:tag",
        "messages": [{"role": "user", "content": "prompt"}],
        "stream": True,
        "options": {"temperature": 0, "num_predict": 1_024 if structured else MAX_ANSWER_TOKENS},
        **({"format": ITERATIVE_RESPONSE_SCHEMA} if structured else {}),
    }
    assert request.extensions["timeout"] == dict.fromkeys(["connect", "read", "write", "pool"], 12)
    assert stream.closed and transport.closed
    cancellation.cancel()
    with pytest.raises(RuntimeError, match="only be used once"):
        generate("p", "m", "http://ollama", cancellation)


def test_intent_generation_uses_intent_schema():
    transport = FakeTransport(FakeStream([frame("{}", True)]))
    assert (
        generate(
            "question",
            "model",
            "http://ollama",
            GenerationCancellation(),
            intent=True,
            transport=transport,
        )
        == "{}"
    )
    payload = json.loads(transport.request.content)
    assert payload["format"] == INTENT_RESPONSE_SCHEMA
    assert payload["options"]["num_predict"] == 1_024


@pytest.mark.parametrize("initial", [True, False])
@pytest.mark.parametrize("supports_thinking", [True, False])
def test_iterative_thinking_and_token_limits_follow_capabilities(initial, supports_thinking):
    metadata = {"capabilities": ["completion"]}
    if supports_thinking:
        metadata = {
            "capabilities": ["completion", "thinking"],
            "thinking": {"values": [False, True]},
        }
    transport = FakeTransport(FakeStream([frame("{}", True)]), metadata=metadata)
    generate(
        "question",
        "qwen3:8b",
        "http://ollama",
        GenerationCancellation(),
        structured=True,
        initial_planning=initial,
        transport=transport,
    )
    payload = json.loads(transport.request.content)
    assert payload["options"]["num_predict"] == (2_048 if initial else 1_024)
    if supports_thinking:
        assert payload["think"] is initial
    else:
        assert "think" not in payload


@pytest.mark.parametrize(
    "metadata",
    [
        {},
        {"capabilities": ["thinking"]},
        {"capabilities": ["thinking"], "thinking": {"values": []}},
    ],
)
def test_iterative_rejects_missing_or_unsupported_thinking_metadata(metadata):
    transport = FakeTransport(FakeStream([frame("{}", True)]), metadata=metadata)
    with pytest.raises(ValueError, match="capability metadata|thinking setting"):
        generate(
            "question",
            "model",
            "http://ollama",
            GenerationCancellation(),
            structured=True,
            initial_planning=True,
            transport=transport,
        )
    assert transport.request is None


def test_model_capability_failure_does_not_generate():
    requests = []

    def respond(request):
        requests.append(request.url.path)
        return httpx.Response(503)

    with pytest.raises(httpx.HTTPStatusError):
        generate(
            "question",
            "model",
            "http://ollama",
            GenerationCancellation(),
            structured=True,
            initial_planning=True,
            transport=httpx.MockTransport(respond),
        )
    assert requests == ["/api/show"]


@pytest.mark.parametrize("compressed", [True, False])
def test_model_capability_response_is_bounded(compressed):
    headers = {"content-encoding": "gzip"} if compressed else {}

    def respond(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(
            200, headers=headers, stream=FakeStream([b"x" * (MAX_STREAM_BYTES + 1)])
        )

    with pytest.raises(ValueError, match="must not be compressed|exceeds the size limit"):
        generate(
            "question",
            "model",
            "http://ollama",
            GenerationCancellation(),
            structured=True,
            initial_planning=True,
            transport=httpx.MockTransport(respond),
        )


def test_cancel_during_model_capability_lookup():
    waiting = threading.Event()

    async def respond(_request):
        waiting.set()
        await asyncio.Event().wait()

    cancellation = GenerationCancellation()
    thread, result = run_in_thread(
        lambda: generate(
            "question",
            "model",
            "http://ollama",
            cancellation,
            structured=True,
            initial_planning=True,
            transport=httpx.MockTransport(respond),
        )
    )
    assert waiting.wait(3)
    cancellation.cancel()
    assert isinstance(finish(thread, result), GenerationCancelled)


def test_structured_generation_reports_truncation():
    truncated = b'{"message":{"content":"{"},"done":true,"done_reason":"length"}\n'
    transport = FakeTransport(FakeStream([truncated]))
    with pytest.raises(ValueError, match="truncated at the output token limit"):
        generate(
            "question",
            "qwen3:8b",
            "http://ollama",
            GenerationCancellation(),
            intent=True,
            transport=transport,
        )
    assert transport.closed


def test_transport_rejects_conflicting_schema_modes():
    cancellation = GenerationCancellation()
    with pytest.raises(ValueError, match="only one structured response mode"):
        generate("q", "model", "http://ollama", cancellation, intent=True, structured=True)


def test_general_agent_uses_its_own_structured_schema():
    from rag_repo.core.agent_harness import REPOSITORY_FREE_DECISION_SCHEMA

    transport = FakeTransport(FakeStream([frame("{}", True)]))
    generate(
        "question",
        "model",
        "http://ollama",
        GenerationCancellation(),
        agent_decision=True,
        repository_free_decision=True,
        transport=transport,
    )
    payload = json.loads(transport.request.content)
    assert payload["format"] == REPOSITORY_FREE_DECISION_SCHEMA


def test_agent_finish_only_schema_excludes_tool_actions():
    import jsonschema

    transport = FakeTransport(FakeStream([frame("{}", True)]))
    generate(
        "question",
        "model",
        "http://ollama",
        GenerationCancellation(),
        agent_decision=True,
        agent_finish_only=True,
        transport=transport,
    )
    schema = json.loads(transport.request.content)["format"]
    jsonschema.validate({"action": "finish", "evidence": ["S1"]}, schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"action": "search", "query": "UI"}, schema)


@pytest.mark.parametrize(
    ("mode", "schema"),
    [
        ("evidence_selection", EVIDENCE_SELECTION_SCHEMA),
        ("evidence_explanation", EVIDENCE_EXPLANATION_SCHEMA),
        ("evidence_evaluation", EVIDENCE_EVALUATION_SCHEMA),
    ],
)
def test_evidence_requests_use_their_schema_and_token_limit(mode, schema):
    transport = FakeTransport(FakeStream([frame("{}", True)]))
    generate(
        "question",
        "qwen3:8b",
        "http://ollama",
        GenerationCancellation(),
        transport=transport,
        **{mode: True},
    )
    payload = json.loads(transport.request.content)
    assert payload["format"] == schema
    assert payload["options"]["num_predict"] == (2_048 if mode == "evidence_evaluation" else 1_024)
    assert "think" not in payload


def test_stream_rejects_oversized_unterminated_frame():
    transport = FakeTransport(FakeStream([b"x" * (MAX_STREAM_BYTES + 1)]))
    with pytest.raises(ValueError, match="stream size limit"):
        generate("q", "model", "http://ollama", GenerationCancellation(), transport=transport)
    assert transport.stream.closed


def test_stream_rejects_oversized_accumulated_content():
    transport = FakeTransport(FakeStream([frame("x" * (MAX_ANSWER_CHARS + 1), True)]))
    with pytest.raises(ValueError, match="response exceeds the size limit"):
        generate("q", "model", "http://ollama", GenerationCancellation(), transport=transport)


def test_final_frame_without_newline():
    transport = FakeTransport(FakeStream([frame("complete", True).rstrip(b"\n")]))
    assert (
        generate("q", "model", "http://ollama", GenerationCancellation(), transport=transport)
        == "complete"
    )


def test_many_frames_in_one_chunk():
    transport = FakeTransport(FakeStream([frame("a", False) * 300 + frame("b", True)]))
    assert (
        generate("q", "model", "http://ollama", GenerationCancellation(), transport=transport)
        == "a" * 300 + "b"
    )


def test_slow_stream_has_overall_deadline():
    class SlowStream(FakeStream):
        async def __aiter__(self):
            while True:
                await asyncio.sleep(0.01)
                yield b" "

    transport = FakeTransport(SlowStream([]))
    with pytest.raises(TimeoutError, match="total time limit"):
        generate(
            "q",
            "model",
            "http://ollama",
            GenerationCancellation(),
            timeout_seconds=0.1,
            overall_timeout_seconds=0.1,
            transport=transport,
        )
    assert transport.stream.closed and transport.closed


def test_active_generation_can_exceed_idle_timeout(monkeypatch):
    monkeypatch.setattr(ollama_transport, "MAX_TOTAL_GENERATION_SECONDS", 1.0)

    class ActiveStream(FakeStream):
        async def __aiter__(self):
            for _ in range(5):
                await asyncio.sleep(0.02)
                yield frame("", False)
            yield frame("done", True)

    transport = FakeTransport(ActiveStream([]))
    assert (
        generate(
            "q",
            "model",
            "http://ollama",
            GenerationCancellation(),
            timeout_seconds=0.05,
            transport=transport,
        )
        == "done"
    )


def test_cancel_before_start_never_opens_client():
    cancellation = GenerationCancellation()
    cancellation.cancel()
    transport = FakeTransport(FakeStream([]))
    with pytest.raises(GenerationCancelled):
        generate("p", "m", "http://ollama", cancellation, transport=transport)
    assert transport.request is None


@pytest.mark.parametrize("wait_headers", [True, False])
def test_cancel_during_headers_or_stream_closes_resources(wait_headers):
    stream = FakeStream([frame("partial", False)], wait=True)
    transport = FakeTransport(stream, wait_headers=wait_headers)
    cancellation = GenerationCancellation()
    thread, result = run_in_thread(
        lambda: generate("p", "m", "http://ollama", cancellation, transport=transport)
    )
    assert (transport.waiting if wait_headers else stream.waiting).wait(3)
    cancellation.cancel()
    cancellation.cancel()
    assert isinstance(finish(thread, result), GenerationCancelled)
    assert transport.closed
    if not wait_headers:
        assert stream.closed


def test_repeated_cancel_does_not_interrupt_stream_cleanup():
    class SlowClosingStream(FakeStream):
        async def aclose(self):
            self.loop = asyncio.get_running_loop()
            self.release = asyncio.Event()
            self.closing.set()
            await self.release.wait()
            await super().aclose()

    stream = SlowClosingStream([], wait=True)
    stream.closing = threading.Event()
    transport = FakeTransport(stream)
    cancellation = GenerationCancellation()
    thread, result = run_in_thread(
        lambda: generate("p", "m", "http://ollama", cancellation, transport=transport)
    )
    assert stream.waiting.wait(3)
    cancellation.cancel()
    assert stream.closing.wait(3)
    cancellation.cancel()
    stream.loop.call_soon_threadsafe(stream.release.set)
    assert isinstance(finish(thread, result), GenerationCancelled)
    assert stream.closed and transport.closed


def test_cancellation_is_isolated_across_requests():
    first = GenerationCancellation()
    second = GenerationCancellation()
    first_stream = FakeStream([], wait=True)
    first_transport = FakeTransport(first_stream)
    thread, result = run_in_thread(
        lambda: generate("p", "m", "http://ollama", first, transport=first_transport)
    )
    assert first_stream.waiting.wait(3)
    first.cancel()
    second_stream = FakeStream([frame("independent", True)])
    assert (
        generate("p", "m", "http://ollama", second, transport=FakeTransport(second_stream))
        == "independent"
    )
    assert isinstance(finish(thread, result), GenerationCancelled)
    assert first_stream.closed and first_transport.closed


def test_cancel_after_stream_completion_before_result_is_published():
    class PausedFinish(GenerationCancellation):
        def __init__(self):
            super().__init__()
            self.finishing = threading.Event()
            self.proceed = threading.Event()

        def _finish(self):
            self.finishing.set()
            assert self.proceed.wait(3)
            return super()._finish()

    cancellation = PausedFinish()
    stream = FakeStream([frame("stale", True)])
    transport = FakeTransport(stream)
    thread, result = run_in_thread(
        lambda: generate("p", "m", "http://ollama", cancellation, transport=transport)
    )
    assert cancellation.finishing.wait(3)
    cancellation.cancel()
    cancellation.proceed.set()
    assert isinstance(finish(thread, result), GenerationCancelled)
    assert stream.closed and transport.closed


@pytest.mark.parametrize(
    ("chunks", "error", "match"),
    [
        ([b'{"error":"model missing"}\n'], RuntimeError, "model missing"),
        ([b"not json\n"], ValueError, "Expecting value"),
        ([b"[]\n"], ValueError, "response frame"),
        ([b'{"message":{"content":[]}, "done":true}\n'], ValueError, "unsupported"),
        ([b'{"message":{"content":"x"}}\n'], ValueError, "completion status"),
        ([frame("partial", False)], ValueError, "before its final response"),
    ],
)
def test_invalid_or_failed_responses_are_reported_and_closed(chunks, error, match):
    stream = FakeStream(chunks)
    transport = FakeTransport(stream)
    with pytest.raises(error, match=match):
        generate("p", "m", "http://ollama", GenerationCancellation(), transport=transport)
    assert stream.closed and transport.closed


def test_http_error_is_reported_and_closed():
    stream = FakeStream([b"unavailable"])
    transport = FakeTransport(stream, status=503)
    with pytest.raises(httpx.HTTPStatusError):
        generate("p", "m", "http://ollama", GenerationCancellation(), transport=transport)
    assert stream.closed and transport.closed


def test_timeout_is_propagated():
    async def fail(_request):
        raise httpx.ReadTimeout("timed out")

    with pytest.raises(httpx.ReadTimeout, match="timed out"):
        generate(
            "p",
            "m",
            "http://ollama",
            GenerationCancellation(),
            transport=httpx.MockTransport(fail),
        )
