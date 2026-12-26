"""Cancellable, per-request Ollama chat transport.

Cancellation closes the local HTTP stream; it does not guarantee that Ollama
stops inference. Run ``generate`` in a worker thread and call ``cancel`` from
another thread. Each cancellation object is single-use.
"""

import asyncio
import threading
from typing import Any

import httpx

from rag_repo.api.auth import strict_json_loads
from rag_repo.core.agent_harness import (
    AGENT_DECISION_SCHEMA,
    AGENT_FINISH_DECISION_SCHEMA,
    REPOSITORY_FREE_DECISION_SCHEMA,
    REPOSITORY_FREE_FINISH_SCHEMA,
)
from rag_repo.core.retrieval import (
    EVIDENCE_EVALUATION_SCHEMA,
    EVIDENCE_EXPLANATION_SCHEMA,
    EVIDENCE_SELECTION_SCHEMA,
    INTENT_RESPONSE_SCHEMA,
    ITERATIVE_RESPONSE_SCHEMA,
    MAX_ANSWER_CHARS,
    MAX_ANSWER_TOKENS,
    MAX_EVIDENCE_TOKENS,
    MAX_ITERATIVE_FOLLOWUP_TOKENS,
    MAX_PLANNING_TOKENS,
    MODEL_TIMEOUT_SECONDS,
)

MAX_STREAM_BYTES = 1_048_576
MAX_TOTAL_GENERATION_SECONDS = 300.0


class GenerationCancelled(Exception):
    """The caller cancelled this generation."""


class GenerationCancellation:
    """Thread-safe cancellation handle for exactly one generation."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cancelled = False
        self._started = False
        self._finished = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[Any] | None = None

    def cancel(self) -> None:
        """Cancel this request, including while it waits for response headers."""
        with self._lock:
            if self._finished or self._cancelled:
                return
            self._cancelled = True
            if self._loop is not None and self._task is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)

    def _start(self) -> None:
        with self._lock:
            if self._started:
                raise RuntimeError("A cancellation handle can only be used once.")
            self._started = True
            if self._cancelled:
                self._finished = True
                raise GenerationCancelled("Ollama generation was cancelled.")

    def _register(self) -> None:
        with self._lock:
            if self._cancelled:
                raise GenerationCancelled("Ollama generation was cancelled.")
            self._loop = asyncio.get_running_loop()
            self._task = asyncio.current_task()

    def _unregister(self) -> None:
        with self._lock:
            self._loop = None
            self._task = None

    def _finish(self) -> bool:
        with self._lock:
            self._finished = True
            return self._cancelled


async def _generate(
    url: str,
    payload: dict[str, Any],
    timeout_seconds: float,
    cancellation: GenerationCancellation,
    transport: httpx.AsyncBaseTransport | None,
    thinking: bool | None,
) -> str:
    cancellation._register()
    try:
        async with httpx.AsyncClient(
            timeout=timeout_seconds, transport=transport, trust_env=False
        ) as client:
            if thinking is not None:
                show_url = f"{url.rsplit('/api/chat', 1)[0]}/api/show"
                async with client.stream(
                    "POST",
                    show_url,
                    json={"model": payload["model"]},
                    headers={"Accept-Encoding": "identity"},
                ) as response:
                    response.raise_for_status()
                    encoding = response.headers.get("content-encoding", "identity").lower()
                    if encoding != "identity":
                        raise ValueError("Ollama model metadata must not be compressed.")
                    data = bytearray()
                    async for chunk in response.aiter_raw():
                        if len(chunk) > MAX_STREAM_BYTES - len(data):
                            raise ValueError("The Ollama model metadata exceeds the size limit.")
                        data.extend(chunk)
                metadata = strict_json_loads(data.decode("utf-8"))
                if not isinstance(metadata, dict) or not isinstance(
                    metadata.get("capabilities"), list
                ):
                    raise ValueError("Ollama returned invalid model capability metadata.")
                if "thinking" in metadata["capabilities"]:
                    settings = metadata.get("thinking")
                    values = settings.get("values") if isinstance(settings, dict) else None
                    if not isinstance(values, list) or not any(
                        value is thinking for value in values
                    ):
                        raise ValueError(
                            "Ollama cannot apply the requested thinking setting for this model."
                        )
                    payload["think"] = thinking
            async with client.stream("POST", url, json=payload) as response:
                response.raise_for_status()
                parts: list[str] = []
                content_length = 0

                async def lines():
                    pending = bytearray()
                    search_from = 0
                    total_bytes = 0
                    async for chunk in response.aiter_bytes():
                        total_bytes += len(chunk)
                        if total_bytes > MAX_STREAM_BYTES:
                            raise ValueError("The Ollama response exceeds the stream size limit.")
                        pending.extend(chunk)
                        start = 0
                        while True:
                            end = pending.find(b"\n", search_from)
                            if end < 0:
                                if start:
                                    del pending[:start]
                                search_from = len(pending)
                                break
                            yield bytes(pending[start:end])
                            start = end + 1
                            search_from = start
                    if pending:
                        yield bytes(pending)

                frame_count = 0
                async for line in lines():
                    frame_count += 1
                    if frame_count % 128 == 0:
                        await asyncio.sleep(0)
                    if not line.strip():
                        continue
                    frame = strict_json_loads(line.decode("utf-8"))
                    if not isinstance(frame, dict):
                        raise ValueError("Invalid Ollama response frame.")
                    if "error" in frame:
                        raise RuntimeError(f"Ollama generation failed: {frame['error']}")
                    message = frame.get("message")
                    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
                        raise ValueError("The language model returned an unsupported response.")
                    content_length += len(message["content"])
                    if content_length > MAX_ANSWER_CHARS:
                        raise ValueError("The language model response exceeds the size limit.")
                    parts.append(message["content"])
                    done = frame.get("done")
                    if not isinstance(done, bool):
                        raise ValueError("Invalid Ollama response completion status.")
                    if done:
                        if payload.get("format") and frame.get("done_reason") == "length":
                            raise ValueError(
                                "The structured model response was truncated at the output "
                                "token limit."
                            )
                        return "".join(parts)
                raise ValueError("Ollama generation ended before its final response.")
    finally:
        cancellation._unregister()


def generate(
    prompt: str,
    model: str,
    base_url: str,
    cancellation: GenerationCancellation,
    timeout_seconds: float = MODEL_TIMEOUT_SECONDS,
    *,
    structured: bool = False,
    intent: bool = False,
    evidence_selection: bool = False,
    evidence_explanation: bool = False,
    evidence_evaluation: bool = False,
    agent_decision: bool = False,
    agent_finish_only: bool = False,
    repository_free_decision: bool = False,
    initial_planning: bool = False,
    overall_timeout_seconds: float | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str:
    """Generate text synchronously; call only from a thread without an event loop.

    The optional transport is owned and closed by this request's HTTP client.
    HTTP, timeout, protocol and JSON errors propagate to the caller.
    """
    if (
        sum(
            (
                structured,
                intent,
                evidence_selection,
                evidence_explanation,
                evidence_evaluation,
                agent_decision,
            )
        )
        > 1
    ):
        raise ValueError("Choose only one structured response mode.")
    if initial_planning and not structured:
        raise ValueError("Initial planning requires the iterative response schema.")
    if agent_finish_only and not agent_decision:
        raise ValueError("Finish-only decisions require agent decision mode.")
    if repository_free_decision and not agent_decision:
        raise ValueError("Repository-free decisions require agent decision mode.")
    if overall_timeout_seconds is not None and overall_timeout_seconds <= 0:
        raise ValueError("The total model timeout must be positive.")
    cancellation._start()
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "options": {
            "temperature": 0,
            "num_predict": (
                MAX_PLANNING_TOKENS
                if initial_planning
                else MAX_ANSWER_TOKENS
                if evidence_evaluation
                else MAX_EVIDENCE_TOKENS
                if evidence_selection or evidence_explanation
                else MAX_ITERATIVE_FOLLOWUP_TOKENS
                if structured or intent or agent_decision
                else MAX_ANSWER_TOKENS
            ),
        },
    }
    thinking = (
        initial_planning
        if (
            structured
            or intent
            or evidence_selection
            or evidence_explanation
            or evidence_evaluation
            or agent_decision
        )
        else None
    )
    if structured:
        payload["format"] = ITERATIVE_RESPONSE_SCHEMA
    elif intent:
        payload["format"] = INTENT_RESPONSE_SCHEMA
    elif evidence_selection:
        payload["format"] = EVIDENCE_SELECTION_SCHEMA
    elif evidence_explanation:
        payload["format"] = EVIDENCE_EXPLANATION_SCHEMA
    elif evidence_evaluation:
        payload["format"] = EVIDENCE_EVALUATION_SCHEMA
    elif agent_decision:
        if repository_free_decision:
            payload["format"] = (
                REPOSITORY_FREE_FINISH_SCHEMA
                if agent_finish_only
                else REPOSITORY_FREE_DECISION_SCHEMA
            )
        else:
            payload["format"] = (
                AGENT_FINISH_DECISION_SCHEMA if agent_finish_only else AGENT_DECISION_SCHEMA
            )
    try:

        async def run_with_deadline() -> str:
            total_timeout = (
                overall_timeout_seconds
                if overall_timeout_seconds is not None
                else max(timeout_seconds, MAX_TOTAL_GENERATION_SECONDS)
            )
            try:
                return await asyncio.wait_for(
                    _generate(
                        f"{base_url.rstrip('/')}/api/chat",
                        payload,
                        timeout_seconds,
                        cancellation,
                        transport,
                        thinking,
                    ),
                    timeout=total_timeout,
                )
            except TimeoutError as exc:
                raise TimeoutError(
                    f"The model response exceeded its {total_timeout:.1f}-second total time limit."
                ) from exc

        result = asyncio.run(run_with_deadline())
    except asyncio.CancelledError as exc:
        raise GenerationCancelled("Ollama generation was cancelled.") from exc
    finally:
        cancelled = cancellation._finish()
    if cancelled:
        raise GenerationCancelled("Ollama generation was cancelled.")
    return result
