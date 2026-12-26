"""Session-owned background answers without Streamlit state or UI access."""

from __future__ import annotations

import logging
import sys
from copy import deepcopy
from dataclasses import dataclass, field
from math import isfinite
from threading import TIMEOUT_MAX, BoundedSemaphore, Event, Lock, Thread
from time import monotonic, perf_counter
from typing import Any, Callable

from rag_repo.api.ollama_transport import GenerationCancellation, GenerationCancelled, generate
from rag_repo.core.agent_harness import AgentHarnessError, run_agent_harness
from rag_repo.core.answer_contract import (
    AnswerActivity,
    AnswerContext,
    AnswerSource,
    FrozenFields,
    LogicalAnswerProgress,
    LogicalAnswerResult,
    normalize_activity,
)
from rag_repo.core.chunking import expand_chunk_lines
from rag_repo.core.indexing import (
    hybrid_search,
    hybrid_search_all,
    keyword_search,
    keyword_search_all,
    search,
    search_all,
    semantic_rerank,
)
from rag_repo.core.retrieval import (
    MAX_EVIDENCE_SOURCES,
    MAX_ITERATIVE_MODEL_CALLS,
    MODEL_TIMEOUT_SECONDS,
    IterativeSearchBudget,
    Source,
    answer_question,
    evaluate_evidence,
    iterative_search,
    prefer_source_mix,
)
from rag_repo.core.services import index_is_current, retrieve_sources

MAX_CONCURRENT_ANSWERS = 4
_answer_slots = BoundedSemaphore(MAX_CONCURRENT_ANSWERS)
LOGGER = logging.getLogger(__name__)


class AnswerWorkerBusyError(RuntimeError):
    """Raised when all answer workers are occupied."""

    public_message = "The assistant is busy. Wait for another answer to finish."

    def __init__(self) -> None:
        super().__init__(self.public_message)


@dataclass
class AnswerWorker:
    """Run one answer; cancellation and results never cross session boundaries."""

    work: Callable[[AnswerWorker], Any]
    lease_timeout_seconds: float | None = None
    _cancelled: Event = field(default_factory=Event, init=False)
    _done: Event = field(default_factory=Event, init=False)
    _lock: Lock = field(default_factory=Lock, init=False)
    _request: GenerationCancellation | None = field(default=None, init=False)
    _result: Any = field(default=None, init=False)
    _error: Exception | None = field(default=None, init=False)
    _started: bool = field(default=False, init=False)
    _start_token: object | None = field(default=None, init=False)
    _worker_claimed: bool = field(default=False, init=False)
    _snapshot: AnswerResult | None = field(default=None, init=False)
    _revision: int = field(default=0, init=False)
    _lease_deadline: float | None = field(default=None, init=False)
    _done_callbacks: list[Callable[[], None]] = field(default_factory=list, init=False)

    def add_done_callback(self, callback: Callable[[], None]) -> None:
        """Run a completion callback once the worker has published its final outcome."""
        with self._lock:
            completed = self._done.is_set()
            if not completed:
                self._done_callbacks.append(callback)
        if completed:
            callback()

    def start(self) -> None:
        if self.lease_timeout_seconds is not None and (
            not isfinite(self.lease_timeout_seconds)
            or not 0 < self.lease_timeout_seconds <= TIMEOUT_MAX
        ):
            raise ValueError(
                "The answer worker lease must be finite and within the supported range."
            )
        token = object()
        admitted = False
        started = False
        try:
            with self._lock:
                if self._started:
                    raise RuntimeError("An answer worker can only be started once.")
                if not _answer_slots.acquire(blocking=False):
                    raise AnswerWorkerBusyError()
                admitted = True
                self._started = True
                self._start_token = token
                self._worker_claimed = False
                if self.lease_timeout_seconds is not None:
                    self._lease_deadline = monotonic() + self.lease_timeout_seconds
            Thread(target=self._run, args=(token,), daemon=True, name="repository-answer").start()
            if self.lease_timeout_seconds is not None:
                Thread(
                    target=self._watch_lease,
                    args=(token,),
                    daemon=True,
                    name="repository-answer-lease",
                ).start()
            started = True
        finally:
            if admitted and not started:
                with self._lock:
                    claimed = self._worker_claimed
                    if not claimed:
                        self._start_token = None
                        self._started = False
                if claimed:
                    self.cancel()
                else:
                    _answer_slots.release()

    def _run(self, token: object) -> None:
        with self._lock:
            if self._start_token is not token:
                return
            self._worker_claimed = True
        result = None
        error = None
        try:
            self.check()
            result = self.work(self)
        except Exception as exc:
            error = exc
        finally:
            callbacks = []
            with self._lock:
                if self._lease_deadline is not None and monotonic() >= self._lease_deadline:
                    self._cancelled.set()
                if not self._cancelled.is_set():
                    self._result = result
                    self._error = error
                _answer_slots.release()
                self._done.set()
                callbacks = self._done_callbacks
                self._done_callbacks = []
            for callback in callbacks:
                try:
                    callback()
                except Exception:
                    LOGGER.exception("Answer completion callback failed.")

    def check(self) -> None:
        if self._cancelled.is_set():
            raise GenerationCancelled("Answer stopped.")

    def cancel(self) -> bool:
        with self._lock:
            if self._done.is_set():
                return False
            self._cancelled.set()
            request = self._request
        if request is not None:
            request.cancel()
        return True

    def heartbeat(self) -> None:
        request = None
        with self._lock:
            if (
                self._lease_deadline is not None
                and not self._cancelled.is_set()
                and not self._done.is_set()
            ):
                now = monotonic()
                if now >= self._lease_deadline:
                    self._cancelled.set()
                    request = self._request
                elif self.lease_timeout_seconds is not None:
                    self._lease_deadline = now + self.lease_timeout_seconds
        if request is not None:
            request.cancel()

    def cancelled(self) -> bool:
        return self._cancelled.is_set()

    def _watch_lease(self, token: object) -> None:
        while True:
            with self._lock:
                if (
                    self._start_token is not token
                    or self._lease_deadline is None
                    or self._done.is_set()
                ):
                    return
                remaining = self._lease_deadline - monotonic()
                if remaining <= 0:
                    self._cancelled.set()
                    request = self._request
                else:
                    request = None
            if remaining <= 0:
                if request is not None:
                    request.cancel()
                return
            if self._done.wait(remaining):
                return

    def generate(
        self,
        prompt: str,
        model: str,
        base_url: str,
        timeout_seconds: float,
        *,
        overall_timeout_seconds: float | None = None,
        **mode: bool,
    ) -> str:
        request = GenerationCancellation()
        with self._lock:
            self.check()
            self._request = request
        try:
            result = generate(
                prompt,
                model,
                base_url,
                request,
                timeout_seconds,
                overall_timeout_seconds=overall_timeout_seconds,
                **mode,
            )
            self.check()
            return result
        finally:
            with self._lock:
                if self._request is request:
                    self._request = None

    def outcome(self) -> tuple[bool, Any, Exception | None]:
        if not self._done.is_set():
            return False, None, None
        with self._lock:
            if self._cancelled.is_set():
                return True, None, None
            return True, self._result, self._error

    def publish(self, result: AnswerResult) -> None:
        """Publish from the worker thread; readers only access snapshots."""
        with self._lock:
            self._snapshot = deepcopy(result)
            self._revision += 1
            self._snapshot.revision = self._revision

    def snapshot(self) -> AnswerResult | None:
        with self._lock:
            return deepcopy(self._snapshot)


@dataclass
class AnswerResult:
    answer: str = ""
    sources: list[Source] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    evidence_numbers: list[int] = field(default_factory=list)
    incomplete_source_numbers: list[int] = field(default_factory=list)
    stale: list[tuple[str, str]] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    phase: str = "Repository check"
    phase_started: float = 0.0
    started: float = 0.0
    logical_result: LogicalAnswerResult | None = None
    logical_progress_enabled: bool = False
    revision: int = 0

    @property
    def logical_activity(self) -> tuple[AnswerActivity, ...]:
        return normalize_activity(self.details.get("activity", []))

    @property
    def logical_progress(self) -> LogicalAnswerProgress | None:
        if not self.logical_progress_enabled:
            return None
        return LogicalAnswerProgress(
            completeness="complete",
            activity=self.logical_activity,
        )


class CancellableBudget(IterativeSearchBudget):
    def __init__(self, worker: AnswerWorker) -> None:
        super().__init__()
        self.worker = worker

    def check(self) -> None:
        self.worker.check()
        super().check()


def answer(
    worker: AnswerWorker,
    *,
    question: str,
    method: str,
    model: str,
    base_url: str,
    loaded: list[tuple[Any, Any, Any, Any]],
    all_repositories: bool,
    get_embeddings: Callable[[], Any],
    context: AnswerContext | None = None,
    prepare_model: Callable[[AnswerWorker, AnswerResult], None] | None = None,
) -> AnswerResult:
    """Run retrieval and generation against the immutable submitted scope."""
    if context is not None and (
        (question, method, model) != (context.question, context.mode, context.model)
        or tuple(repo.identity for repo, _, _, _ in loaded)
        != tuple(snapshot.repository_id for snapshot in context.snapshots)
        or all_repositories != (context.scope.kind == "all")
    ):
        raise ValueError("Answer context does not match the captured execution scope.")
    result = AnswerResult(logical_progress_enabled=context is not None)
    details = result.details = {
        "model_calls": 0,
        "stage": "Checking repositories",
        "objective": None,
        "required": [],
        "distinctions": [],
        "rounds": [],
        "gaps": None,
        "candidate_assessments": [],
        "activity": [],
        "stop_reason": None,
        "tool_steps": 0,
    }
    started = perf_counter()
    phase = perf_counter()
    budget: CancellableBudget | None = None
    agent_deadline: float | None = None
    result.started = started
    result.phase_started = phase
    worker.publish(result)

    def model_call(prompt: str, timeout_seconds: float = MODEL_TIMEOUT_SECONDS, **mode) -> str:
        worker.check()
        if method == "Iterative":
            if details["model_calls"] >= MAX_ITERATIVE_MODEL_CALLS:
                raise ValueError(
                    f"Iterative search exceeded its {MAX_ITERATIVE_MODEL_CALLS}-call limit."
                )
            details["model_calls"] += 1
            worker.publish(result)
        elif method == "Agent" and mode.get("agent_decision"):
            if details["model_calls"] >= 5:
                raise AgentHarnessError(
                    "The agent reached its five-model-decision limit.",
                    stop_reason="tool_step_limit",
                )
            details["model_calls"] += 1
            details["stage"] = "Waiting for validated model action"
            worker.publish(result)
        remaining = None
        if budget is not None:
            remaining = budget.deadline - monotonic()
            budget.check()
        elif method == "Agent" and agent_deadline is not None:
            remaining = agent_deadline - monotonic()
            if remaining <= 0:
                raise AgentHarnessError(
                    "The agent job reached its 300-second deadline.",
                    stop_reason="timed_out",
                )
        try:
            return worker.generate(
                prompt,
                model,
                base_url,
                timeout_seconds,
                overall_timeout_seconds=remaining,
                **mode,
            )
        except TimeoutError:
            if budget is not None:
                budget.check()
            raise

    try:
        if prepare_model is not None:
            worker.check()
            prepare_model(worker, result)
            worker.check()
            phase = perf_counter()
            result.phase = "Repository check"
            result.details["stage"] = "Checking repositories"
            result.phase_started = phase
            worker.publish(result)
        if method == "Agent" and not loaded:
            result.details["stage"] = "Agent choosing display actions"
            result.phase = "Model response"
            result.phase_started = perf_counter()
            agent_deadline = monotonic() + 300
            worker.publish(result)

            def publish_general(events: list[dict[str, Any]]) -> None:
                details["activity"] = events
                details["tool_steps"] = sum(
                    1 for event in events if event["action"] in {"Show code", "Show Mermaid"}
                )
                worker.publish(result)

            agent = run_agent_harness(
                question=question,
                model_decision=lambda prompt: model_call(
                    prompt, agent_decision=True, repository_free_decision=True
                ),
                finish_decision=lambda prompt: model_call(
                    prompt,
                    agent_decision=True,
                    repository_free_decision=True,
                    agent_finish_only=True,
                ),
                check=worker.check,
                event_callback=publish_general,
            )
            result.answer = agent.answer
            details["activity"] = agent.activity
            details["stop_reason"] = agent.stop_reason
            worker.check()
            result.timings["Model response"] = perf_counter() - phase
            result.phase = ""
            return result

        for repository, _, _, metadata in loaded:
            worker.check()
            try:
                current = index_is_current(repository.path, metadata)
            except (OSError, RuntimeError, ValueError) as exc:
                raise ValueError(
                    f"{repository.label}: Could not check repository changes: {exc}. "
                    "Select this repository and Build / refresh index."
                ) from exc
            if not current:
                result.stale.append((repository.identity, metadata["created_at"]))
        result.timings["Repository check"] = perf_counter() - phase
        result.phase = ""
        worker.check()
        if result.stale:
            return result

        phase = perf_counter()
        result.phase = "Retrieval"
        result.phase_started = phase
        worker.publish(result)
        indexes = [(repository, index, chunks) for repository, index, chunks, _ in loaded]
        if method == "Agent":
            details["stage"] = "Agent choosing bounded read-only actions"
            worker.publish(result)
            agent_deadline = monotonic() + 300
            embedding_model = get_embeddings()
            worker.check()

            def agent_search(query: str) -> list[Any]:
                worker.check()
                if all_repositories:
                    matches = hybrid_search_all(
                        indexes,
                        embedding_model,
                        query,
                        limit=MAX_EVIDENCE_SOURCES,
                        check=worker.check,
                    )
                else:
                    repository, index, chunks = indexes[0]
                    matches = [
                        Source(repository.label, chunk)
                        for chunk in hybrid_search(
                            index,
                            chunks,
                            embedding_model,
                            query,
                            limit=MAX_EVIDENCE_SOURCES,
                            check=worker.check,
                        )
                    ]
                worker.check()
                return matches

            def agent_decision(prompt: str) -> str:
                return model_call(prompt, agent_decision=True)

            def agent_finish_decision(prompt: str) -> str:
                return model_call(
                    prompt,
                    agent_decision=True,
                    agent_finish_only=True,
                )

            def agent_final(prompt: str) -> str:
                return model_call(prompt)

            agent = run_agent_harness(
                question=question,
                model_decision=agent_decision,
                finish_decision=agent_finish_decision,
                final_answer=agent_final,
                search=agent_search,
                check=worker.check,
                event_callback=lambda events: (
                    result.details.update(
                        activity=list(events),
                        tool_steps=sum(
                            1
                            for item in events
                            if item["action"] in {"Search", "Inspect", "Show code", "Show Mermaid"}
                        ),
                    )
                    or worker.publish(result)
                ),
            )
            sources = agent.sources
            result.answer = agent.answer
            result.details["activity"] = agent.activity
            result.details["stop_reason"] = agent.stop_reason
            result.details["tool_steps"] = sum(
                1
                for item in agent.activity
                if item["action"] in {"Search", "Inspect", "Show code", "Show Mermaid"}
            )
            details["stage"] = (
                "Agent answered with bounded evidence"
                if agent.stop_reason == "answered"
                else f"Agent stopped: {agent.stop_reason}"
            )
            worker.publish(result)
        elif method != "Iterative":
            embedding_model = get_embeddings()
            worker.check()
            sources = retrieve_sources(
                indexes,
                embedding_model,
                question,
                method,
                all_repositories=all_repositories,
                limit=MAX_EVIDENCE_SOURCES + 1,
                check=worker.check,
                search_functions={
                    "semantic": (search, search_all),
                    "keyword": (keyword_search, keyword_search_all),
                    "hybrid": (hybrid_search, hybrid_search_all),
                },
                source_mixer=prefer_source_mix,
            )
            worker.check()
        else:
            details["stage"] = "Preparing Hybrid and semantic bootstrap candidates"
            worker.publish(result)
            budget = CancellableBudget(worker)
            budget.check_scope(chunk for _, _, chunks in indexes for chunk in chunks)
            candidates = [
                Source(
                    repository.label,
                    chunk,
                    repository.identity if all_repositories else None,
                )
                for repository, _, chunks in indexes
                for chunk in chunks
            ]
            budget.check()
            embedding_model = get_embeddings()
            budget.check()
            if all_repositories:
                bootstrap = hybrid_search_all(
                    indexes, embedding_model, question, check=budget.check
                )
                budget.check()
                anchors = search_all(
                    indexes, embedding_model, question, limit=10, check=budget.check
                )
            else:
                repository, index, chunks = indexes[0]
                bootstrap = [
                    Source(repository.label, chunk)
                    for chunk in hybrid_search(
                        index, chunks, embedding_model, question, check=budget.check
                    )
                ]
                budget.check()
                anchors = [
                    Source(repository.label, chunk)
                    for chunk in search(
                        index, chunks, embedding_model, question, limit=10, check=budget.check
                    )
                ]

            def progress(round_number: int, terms: list[str]) -> None:
                details["rounds"].append((round_number, list(terms)))
                details["stage"] = f"Searching literal round {round_number}"
                worker.publish(result)

            def planning_progress(round_number: int) -> None:
                details["stage"] = (
                    "Interpreting the question and assessing initial candidates"
                    if round_number == 0
                    else f"Assessing evidence after literal round {round_number}"
                )
                worker.publish(result)

            def intent_progress(
                objective: str, required: list[str], distinctions: list[str]
            ) -> None:
                details.update(objective=objective, required=required, distinctions=distinctions)
                worker.publish(result)

            def stop_progress(reason: str) -> None:
                reasons = {
                    "sufficient_evidence": "the model assessed the evidence as sufficient "
                    "(not independently verified)",
                    "no_progress": "no further evidence progress",
                    "no_matches": "no matches in the iterative round; "
                    "Hybrid or semantic candidates may still be used",
                    "round_limit": "the round limit was reached",
                }
                details["stage"] = f"Iterative search stopped: {reasons[reason]}"
                if reason == "round_limit" and len(details["rounds"]) == 3:
                    details["stage"] += "; third-round results were not assessed"
                details["stop_stage"] = details["stage"]
                worker.publish(result)

            def gap_progress(missing: list[str]) -> None:
                details["gaps"] = list(missing)
                worker.publish(result)

            sources = iterative_search(
                question,
                candidates,
                lambda prompt, timeout_seconds=MODEL_TIMEOUT_SECONDS: model_call(
                    prompt,
                    timeout_seconds,
                    structured=True,
                    initial_planning=details["model_calls"] == 0,
                ),
                progress=progress,
                bootstrap_sources=bootstrap,
                planning_progress=planning_progress,
                budget=budget,
                rerank=lambda q, items: semantic_rerank(
                    q, items, embedding_model, check=budget.check
                ),
                stop_progress=stop_progress,
                anchor_sources=anchors,
                gap_progress=gap_progress,
                intent_progress=intent_progress,
            )
            budget = None
        worker.check()
        result.timings["Retrieval"] = perf_counter() - phase
        phase = perf_counter()
        result.phase = "Model response"
        result.phase_started = phase
        worker.publish(result)
        if method == "Iterative":
            stop_stage = details["stage"]
            if details["objective"] is None:
                raise ValueError("Iterative search did not return its validated intent.")
            if not sources:
                result.answer = "No relevant source material was found."
            else:
                evaluation_sources = []
                incomplete: dict[int, bool] = {}
                for number, source in enumerate(sources, 1):
                    if isinstance(source, Source):
                        repository_chunks = next(
                            (
                                chunks
                                for repo, _, chunks, _ in loaded
                                if (
                                    repo.identity == source.identity
                                    if source.identity is not None
                                    else repo.label == source.repository
                                )
                            ),
                            [],
                        )
                        expanded = expand_chunk_lines(source.chunk, repository_chunks)
                        evaluation_sources.append(
                            Source(source.repository, expanded.chunk, source.identity)
                        )
                    else:
                        expanded = expand_chunk_lines(source, indexes[0][2])
                        evaluation_sources.append(expanded.chunk)
                    incomplete[number] = expanded.incomplete_lines

                worker.check()
                details["stage"] = "Evaluating all evidence candidates"
                worker.publish(result)
                numbers, result.answer, assessments = evaluate_evidence(
                    question,
                    evaluation_sources,
                    lambda prompt, timeout_seconds=MODEL_TIMEOUT_SECONDS: model_call(
                        prompt, timeout_seconds, evidence_evaluation=True
                    ),
                )
                worker.check()
                details["candidate_assessments"] = assessments
                result.evidence_numbers = numbers
                result.incomplete_source_numbers = [
                    number for number in incomplete if incomplete[number]
                ]
                sources = evaluation_sources
            details["stage"] = stop_stage
        elif method != "Agent":
            result.answer = answer_question(question, sources, model_call)
        worker.check()
        result.sources = sources
        result.timings["Model response"] = perf_counter() - phase
        result.phase = ""
        return result
    except AgentHarnessError as exc:
        result.details["stop_reason"] = exc.stop_reason
        result.details["activity"] = result.details.get("activity", [])
        details["stage"] = f"Agent stopped: {exc.stop_reason}"
        raise
    finally:
        if result.phase:
            result.timings[result.phase] = perf_counter() - phase
        result.phase = ""
        result.timings["Total"] = perf_counter() - started
        if context is not None:
            error = sys.exc_info()[1]
            stop_reason = details["stop_reason"]
            if isinstance(error, GenerationCancelled) or worker.cancelled():
                outcome = "cancelled"
            elif isinstance(error, AgentHarnessError):
                outcome = error.stop_reason
            elif isinstance(error, TimeoutError):
                outcome = "timed_out"
            elif error is not None or result.stale:
                outcome = "failed"
            else:
                outcome = stop_reason or "failed"
            activity = normalize_activity(details["activity"])
            sources = []
            if outcome == "answered" and result.sources:
                finish = next(
                    (
                        event
                        for event in reversed(details["activity"])
                        if event["action"] == "Finish"
                    ),
                    None,
                )
                ids = list(dict.fromkeys(finish["result"]["source_ids"])) if finish else []
                by_label = {repo.label: repo.identity for repo, _, _, _ in loaded}
                if len(ids) != len(result.sources):
                    raise ValueError("Answer evidence attribution is incomplete.")
                snapshots = {snapshot.repository_id: snapshot for snapshot in context.snapshots}
                for number, (source_id, source) in enumerate(zip(ids, result.sources), 1):
                    repository_id = source.identity or by_label.get(source.repository)
                    if repository_id not in snapshots:
                        raise ValueError("Answer source is outside the captured scope.")
                    chunk = source.chunk
                    sources.append(
                        AnswerSource(
                            evidence_id=source_id,
                            citation_number=number,
                            repository_id=repository_id,
                            repository=snapshots[repository_id].label,
                            path=chunk.path,
                            start_line=chunk.start_line,
                            end_line=chunk.end_line,
                            excerpt=chunk.text,
                        )
                    )
            result.logical_result = LogicalAnswerResult(
                context=context,
                outcome=outcome,
                answer=result.answer if outcome == "answered" else None,
                sources=tuple(sources),
                activity=activity,
                timings=FrozenFields(tuple(result.timings.items())),
                partial=outcome not in {"answered", "insufficient_evidence"} and bool(activity),
                error=(
                    FrozenFields((("code", outcome), ("message", "The agent did not complete.")))
                    if outcome not in {"answered", "insufficient_evidence"}
                    else None
                ),
            )
        worker.publish(result)
