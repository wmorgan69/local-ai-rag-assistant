import json
from threading import BoundedSemaphore, Event, Thread
from types import SimpleNamespace

import pytest
from rag_repo.api import answer_worker
from rag_repo.api.answer_worker import AnswerWorker
from rag_repo.api.ollama_transport import GenerationCancelled
from rag_repo.core.chunking import Chunk
from rag_repo.core.retrieval import IterativeDeadlineError, Source


def test_stop_cancels_active_request_and_blocks_next_call(monkeypatch):
    started = Event()
    calls = []

    class Cancellation:
        def __init__(self):
            self.cancelled = Event()

        def cancel(self):
            self.cancelled.set()

    def generate(_prompt, _model, _url, cancellation, _timeout, **_mode):
        calls.append("call")
        started.set()
        assert cancellation.cancelled.wait(3)
        raise GenerationCancelled()

    monkeypatch.setattr(answer_worker, "GenerationCancellation", Cancellation)
    monkeypatch.setattr(answer_worker, "generate", generate)

    def work(worker):
        worker.generate("first", "model", "url", 1)
        worker.generate("second", "model", "url", 1, structured=True)

    worker = AnswerWorker(work)
    worker.start()
    assert started.wait(3)
    worker.cancel()
    assert worker._done.wait(3)
    assert calls == ["call"]
    assert worker.outcome() == (True, None, None)


def test_cancelled_worker_discards_late_result_and_other_worker_is_independent():
    started = Event()
    release = Event()

    def blocked(_worker):
        started.set()
        assert release.wait(3)
        return "stale"

    first = AnswerWorker(blocked)
    first.start()
    assert started.wait(3)
    first.cancel()
    second = AnswerWorker(lambda _: "fresh")
    second.start()
    assert second._done.wait(3)
    release.set()
    assert first._done.wait(3)
    assert first.outcome() == (True, None, None)
    assert second.outcome() == (True, "fresh", None)


def test_worker_reports_failures():
    def fail(_worker):
        raise ValueError("model unavailable")

    worker = AnswerWorker(fail)
    worker.start()
    assert worker._done.wait(3)
    done, result, error = worker.outcome()
    assert done and result is None
    assert isinstance(error, ValueError)
    assert str(error) == "model unavailable"


def test_worker_publishes_isolated_progress_and_failure_timings(monkeypatch):
    started = Event()
    release = Event()
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)

    def search(*_args, **_kwargs):
        started.set()
        assert release.wait(3)
        raise ValueError("search failed")

    monkeypatch.setattr(answer_worker, "search", search)
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="question",
            method="Semantic",
            model="model",
            base_url="url",
            loaded=[(repository, None, [], {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    try:
        assert started.wait(3)
        snapshot = worker.snapshot()
        assert snapshot.phase == "Retrieval"
        assert "Repository check" in snapshot.timings
        snapshot.details["stage"] = "modified by UI"
        assert worker.snapshot().details["stage"] != "modified by UI"
    finally:
        release.set()
    assert worker._done.wait(3)
    _, _, error = worker.outcome()
    assert isinstance(error, ValueError)
    final = worker.snapshot()
    assert final.phase == ""
    assert {"Repository check", "Retrieval", "Total"} <= final.timings.keys()


def test_worker_cannot_be_started_twice():
    worker = AnswerWorker(lambda _: "answer")
    worker.start()
    with pytest.raises(RuntimeError, match="only be started once"):
        worker.start()


def test_worker_capacity_is_released_only_after_work_finishes(monkeypatch):
    monkeypatch.setattr(answer_worker, "_answer_slots", BoundedSemaphore(1))
    started = Event()
    release = Event()

    def blocked(_worker):
        started.set()
        assert release.wait(3)

    first = AnswerWorker(blocked)
    second = AnswerWorker(lambda _: "answer")
    first.start()
    try:
        assert started.wait(3)
        first.cancel()
        with pytest.raises(RuntimeError, match="assistant is busy"):
            second.start()
    finally:
        release.set()
    assert first._done.wait(3)
    second.start()
    assert second._done.wait(3)
    assert second.outcome() == (True, "answer", None)


def test_expired_session_lease_cancels_but_holds_slot_until_worker_exits(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(answer_worker, "_answer_slots", slots)
    started = Event()
    release = Event()

    def blocked(_worker):
        started.set()
        assert release.wait(3)
        return "late"

    worker = AnswerWorker(blocked, lease_timeout_seconds=0.1)
    worker.start()
    try:
        assert started.wait(3)
        assert worker._cancelled.wait(3)
        worker.heartbeat()
        assert worker.cancelled()
        assert not slots.acquire(blocking=False)
    finally:
        release.set()
    assert worker._done.wait(3)
    assert worker.outcome() == (True, None, None)
    assert slots.acquire(blocking=False)
    slots.release()


def test_heartbeat_extends_worker_lease(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(answer_worker, "monotonic", lambda: now[0])
    started = Event()
    release = Event()

    def blocked(_worker):
        started.set()
        assert release.wait(3)

    worker = AnswerWorker(blocked, lease_timeout_seconds=5)
    worker.start()
    try:
        assert started.wait(3)
        assert worker._lease_deadline == 105.0
        now[0] = 103.0
        worker.heartbeat()
        assert worker._lease_deadline == 108.0
    finally:
        release.set()
    assert worker._done.wait(3)


def test_late_heartbeat_cancels_even_if_lease_watcher_is_delayed(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(answer_worker, "monotonic", lambda: now[0])
    watcher_started = Event()
    release_watcher = Event()
    worker_started = Event()
    release_worker = Event()
    request_cancelled = Event()

    def watch(_worker, _token):
        watcher_started.set()
        assert release_watcher.wait(3)

    def blocked(_worker):
        worker_started.set()
        assert release_worker.wait(3)

    monkeypatch.setattr(AnswerWorker, "_watch_lease", watch)
    worker = AnswerWorker(blocked, lease_timeout_seconds=5)
    worker.start()
    try:
        assert watcher_started.wait(3)
        assert worker_started.wait(3)
        request = answer_worker.GenerationCancellation()
        monkeypatch.setattr(request, "cancel", request_cancelled.set)
        worker._request = request
        now[0] = 105.0
        worker.heartbeat()
        assert worker.cancelled()
        assert request_cancelled.is_set()
    finally:
        release_watcher.set()
        release_worker.set()
    assert worker._done.wait(3)
    assert worker.outcome() == (True, None, None)


def test_late_heartbeat_preserves_answer_completed_before_lease_expiry(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(answer_worker, "monotonic", lambda: now[0])
    worker = AnswerWorker(lambda _: "answer", lease_timeout_seconds=5)
    worker.start()
    assert worker._done.wait(3)
    now[0] = 106.0
    worker.heartbeat()
    assert not worker.cancelled()
    assert worker.outcome() == (True, "answer", None)


def test_worker_finishing_after_lease_expiry_discards_answer_when_watcher_is_delayed(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(answer_worker, "monotonic", lambda: now[0])
    watcher_started = Event()
    release_watcher = Event()
    worker_started = Event()
    release_worker = Event()

    def watch(_worker, _token):
        watcher_started.set()
        assert release_watcher.wait(3)

    def blocked(_worker):
        worker_started.set()
        assert release_worker.wait(3)
        return "late"

    monkeypatch.setattr(AnswerWorker, "_watch_lease", watch)
    worker = AnswerWorker(blocked, lease_timeout_seconds=5)
    worker.start()
    try:
        assert watcher_started.wait(3)
        assert worker_started.wait(3)
        now[0] = 106.0
        release_worker.set()
        assert worker._done.wait(3)
        assert worker.cancelled()
        assert worker.outcome() == (True, None, None)
    finally:
        release_worker.set()
        release_watcher.set()


def test_cancelling_completed_worker_preserves_result():
    worker = AnswerWorker(lambda _: "answer")
    worker.start()
    assert worker._done.wait(3)
    assert not worker.cancel()
    assert worker.outcome() == (True, "answer", None)


@pytest.mark.parametrize(
    "lease", [0, -1, float("nan"), float("inf"), answer_worker.TIMEOUT_MAX * 2]
)
def test_invalid_lease_is_rejected(lease):
    with pytest.raises(ValueError, match="lease must be finite"):
        AnswerWorker(lambda _: None, lease_timeout_seconds=lease).start()


def test_worker_capacity_is_released_if_thread_start_fails(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(answer_worker, "_answer_slots", slots)

    class FailedThread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            raise RuntimeError("thread unavailable")

    monkeypatch.setattr(answer_worker, "Thread", FailedThread)
    worker = AnswerWorker(lambda _: None)
    with pytest.raises(RuntimeError, match="thread unavailable"):
        worker.start()
    assert slots.acquire(blocking=False)
    slots.release()


def test_worker_capacity_is_released_if_thread_construction_fails(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(answer_worker, "_answer_slots", slots)

    def failed_thread(**_kwargs):
        raise MemoryError("thread unavailable")

    monkeypatch.setattr(answer_worker, "Thread", failed_thread)
    with pytest.raises(MemoryError, match="thread unavailable"):
        AnswerWorker(lambda _: None).start()
    assert slots.acquire(blocking=False)
    slots.release()


def test_worker_capacity_is_released_if_registration_is_interrupted(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(answer_worker, "_answer_slots", slots)

    class InterruptedWorker(AnswerWorker):
        def __setattr__(self, name, value):
            if name == "_start_token" and value is not None:
                raise KeyboardInterrupt("interrupted registration")
            super().__setattr__(name, value)

    with pytest.raises(KeyboardInterrupt, match="interrupted registration"):
        InterruptedWorker(lambda _: None).start()
    assert slots.acquire(blocking=False)
    slots.release()


def test_start_failure_after_launch_cancels_worker_without_releasing_its_slot(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(answer_worker, "_answer_slots", slots)
    started = Event()
    release = Event()

    class StartedThread:
        def __init__(self, *, target, args, **_kwargs):
            self.thread = Thread(target=target, args=args, daemon=True)

        def start(self):
            self.thread.start()
            assert started.wait(3)
            raise RuntimeError("interrupted startup")

    def blocked(_worker):
        started.set()
        assert release.wait(3)
        return "late"

    monkeypatch.setattr(answer_worker, "Thread", StartedThread)
    worker = AnswerWorker(blocked)
    try:
        with pytest.raises(RuntimeError, match="interrupted startup"):
            worker.start()
        assert not slots.acquire(blocking=False)
        with pytest.raises(RuntimeError, match="only be started once"):
            worker.start()
    finally:
        release.set()
    assert worker._done.wait(3)
    assert worker.outcome() == (True, None, None)
    assert slots.acquire(blocking=False)
    slots.release()


def test_worker_launched_after_failed_start_does_not_run_or_release_twice(monkeypatch):
    slots = BoundedSemaphore(1)
    monkeypatch.setattr(answer_worker, "_answer_slots", slots)
    release = Event()
    finished = Event()
    ran = Event()

    class DelayedThread:
        def __init__(self, *, target, args, **_kwargs):
            def delayed():
                assert release.wait(3)
                try:
                    target(*args)
                finally:
                    finished.set()

            self.thread = Thread(target=delayed, daemon=True)

        def start(self):
            self.thread.start()
            raise RuntimeError("interrupted startup")

    monkeypatch.setattr(answer_worker, "Thread", DelayedThread)
    worker = AnswerWorker(lambda _: ran.set())
    with pytest.raises(RuntimeError, match="interrupted startup"):
        worker.start()
    assert slots.acquire(blocking=False)
    release.set()
    assert finished.wait(3)
    assert not ran.is_set()
    assert not slots.acquire(blocking=False)
    slots.release()


def test_unexpected_cancellation_is_reported():
    def fail(_worker):
        raise GenerationCancelled("unexpected")

    worker = AnswerWorker(fail)
    worker.start()
    assert worker._done.wait(3)
    done, result, error = worker.outcome()
    assert done and result is None
    assert isinstance(error, GenerationCancelled)


def test_stale_index_prevents_retrieval(monkeypatch):
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: False)
    repository = SimpleNamespace(path="repository", identity="one")
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="question",
            method="Semantic",
            model="model",
            base_url="url",
            loaded=[(repository, None, [], {"created_at": "old"})],
            all_repositories=False,
            get_embeddings=lambda: (_ for _ in ()).throw(AssertionError("unexpected retrieval")),
        )
    )
    worker.start()
    assert worker._done.wait(3)
    done, result, error = worker.outcome()
    assert done and error is None
    assert result.stale == [("one", "old")]


def test_stop_after_blocked_retrieval_prevents_model_call(monkeypatch):
    started = Event()
    release = Event()
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)

    def search(*_args, **_kwargs):
        started.set()
        assert release.wait(3)
        return []

    monkeypatch.setattr(answer_worker, "search", search)
    monkeypatch.setattr(
        answer_worker,
        "answer_question",
        lambda *_args: (_ for _ in ()).throw(AssertionError("unexpected model call")),
    )
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="question",
            method="Semantic",
            model="model",
            base_url="url",
            loaded=[(repository, None, [], {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert started.wait(3)
    worker.cancel()
    release.set()
    assert worker._done.wait(3)
    assert worker.outcome() == (True, None, None)


def test_non_iterative_search_receives_cancellation_check(monkeypatch):
    started = Event()
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)

    def search(*_args, check, **_kwargs):
        started.set()
        while True:
            check()
            Event().wait(0.01)

    monkeypatch.setattr(answer_worker, "search", search)
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="question",
            method="Semantic",
            model="model",
            base_url="url",
            loaded=[(repository, None, [], {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert started.wait(3)
    worker.cancel()
    assert worker._done.wait(3)
    assert worker.outcome() == (True, None, None)


def test_iterative_scope_limit_is_checked_before_loading_embeddings(monkeypatch):
    class LimitedBudget:
        def __init__(self, _worker):
            pass

        def check_scope(self, _chunks):
            raise ValueError("scope limit")

    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "CancellableBudget", LimitedBudget)
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="question",
            method="Iterative",
            model="model",
            base_url="url",
            loaded=[(repository, None, [], {})],
            all_repositories=False,
            get_embeddings=lambda: (_ for _ in ()).throw(AssertionError("unexpected embeddings")),
        )
    )
    worker.start()
    assert worker._done.wait(3)
    _, _, error = worker.outcome()
    assert isinstance(error, ValueError)
    assert str(error) == "scope limit"


def test_iterative_worker_uses_evidence_generation_modes(monkeypatch):
    calls = []
    chunk = Chunk("code.py", 1, 1, "The color is blue.\n")
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [chunk])
    monkeypatch.setattr(answer_worker, "search", lambda *_args, **_kwargs: [chunk])

    def iterative(_question, candidates, generate, *, intent_progress, **_kwargs):
        generate("initial assessment")
        generate("assessment")
        intent_progress("Find the color", ["the color"], [])
        return candidates

    def generate(
        _prompt, _model, _url, _cancellation, _timeout, *, overall_timeout_seconds, **mode
    ):
        calls.append((mode, overall_timeout_seconds))
        if mode.get("evidence_evaluation"):
            return json.dumps(
                {
                    "claims": [
                        {
                            "text": "The color is blue.",
                            "references": [{"option": 1, "quote": "The color is blue."}],
                        }
                    ],
                }
            )
        return "{}"

    monkeypatch.setattr(answer_worker, "iterative_search", iterative)
    monkeypatch.setattr(answer_worker, "generate", generate)
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="What color?",
            method="Iterative",
            model="model",
            base_url="url",
            loaded=[(repository, None, [chunk], {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert worker._done.wait(3)
    done, result, error = worker.outcome()
    assert done and error is None
    assert result.answer == "The color is blue. [1]"
    assert result.sources == [Source("one", chunk)]
    assert [mode for mode, _ in calls] == [
        {"structured": True, "initial_planning": True},
        {"structured": True, "initial_planning": False},
        {"evidence_evaluation": True},
    ]
    assert all(timeout is not None and timeout > 0 for _, timeout in calls[:2])
    assert all(timeout is None for _, timeout in calls[2:])


def test_iterative_worker_assesses_all_candidates_and_cites_multiple_sources(monkeypatch):
    chunks = [
        Chunk("src/first.py", 1, 1, "The color may be green."),
        Chunk("src/second.py", 2, 2, "The configured color is blue."),
        Chunk("docs/third.md", 3, 3, "The release notes confirm blue is the configured color."),
    ]
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: chunks)
    monkeypatch.setattr(answer_worker, "search", lambda *_args, **_kwargs: chunks)
    generation_modes = []
    evaluation_options = []

    def iterative(_question, candidates, generate, *, intent_progress, **_kwargs):
        intent_progress("Find the configured color", ["unrequested proof of imports"], [])
        for _ in range(3):
            generate("planning")
        return candidates

    def generate(
        _prompt, _model, _url, _cancellation, _timeout, *, overall_timeout_seconds, **mode
    ):
        generation_modes.append((mode, overall_timeout_seconds))
        if mode.get("evidence_evaluation"):
            assert "unrequested proof of imports" not in _prompt
            assert "Question interpretation" not in _prompt
            options = json.loads(
                _prompt.split("Evidence options (JSON):\n", 1)[1].split("\n\n", 1)[0]
            )
            evaluation_options.append(options)
            return json.dumps(
                {
                    "claims": [
                        {
                            "text": "The configured color is blue.",
                            "references": [
                                {"option": 2, "quote": chunks[1].text},
                                {"option": 3, "quote": chunks[2].text},
                            ],
                        }
                    ],
                }
            )
        return "{}"

    monkeypatch.setattr(answer_worker, "iterative_search", iterative)
    monkeypatch.setattr(answer_worker, "generate", generate)
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="What color is configured?",
            method="Iterative",
            model="model",
            base_url="url",
            loaded=[(repository, None, chunks, {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert worker._done.wait(3)
    done, result, error = worker.outcome()
    assert done and error is None
    assert result.answer == "The configured color is blue. [2] [3]"
    assert result.evidence_numbers == [2, 3]
    assert result.sources[1].chunk.text == chunks[1].text
    assert result.details["model_calls"] == 4
    assert len(result.details["candidate_assessments"]) == 3
    assert [option["source"] for option in evaluation_options[0]] == [1, 2, 3]
    assert [mode for mode, _ in generation_modes] == [
        {"structured": True, "initial_planning": True},
        {"structured": True, "initial_planning": False},
        {"structured": True, "initial_planning": False},
        {"evidence_evaluation": True},
    ]
    assert all(timeout is not None and timeout > 0 for _, timeout in generation_modes[:3])
    assert all(timeout is None for _, timeout in generation_modes[3:])


def test_stopping_first_evidence_evaluation_does_not_start_retry(monkeypatch):
    chunk = Chunk("src/app.py", 1, 1, "The UI uses TypeScript.")
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    started = Event()
    calls = []

    class Cancellation:
        def __init__(self):
            self._event = Event()

        def cancel(self):
            self._event.set()

    monkeypatch.setattr(answer_worker, "GenerationCancellation", Cancellation)
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [chunk])
    monkeypatch.setattr(answer_worker, "search", lambda *_args, **_kwargs: [chunk])
    monkeypatch.setattr(
        answer_worker,
        "iterative_search",
        lambda _question, candidates, _generate, **kwargs: (
            kwargs["intent_progress"]("Find the UI language", ["language"], []) or candidates
        ),
    )

    def generate(_prompt, _model, _url, cancellation, _timeout, **mode):
        if mode.get("evidence_evaluation"):
            calls.append("evaluation")
            started.set()
            assert cancellation._event.wait(3)
            raise GenerationCancelled("Answer stopped.")
        return "{}"

    monkeypatch.setattr(answer_worker, "generate", generate)
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="What language does the UI use?",
            method="Iterative",
            model="model",
            base_url="url",
            loaded=[(repository, None, [chunk], {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert started.wait(3)
    worker.cancel()
    assert worker._done.wait(3)
    assert calls == ["evaluation"]
    assert worker.outcome() == (True, None, None)


def test_iterative_expands_sources_with_their_repository_identity(monkeypatch):
    selected = Chunk("src/app.py", 2, 2, "X" * 200 + " current UI language")
    repositories = [
        SimpleNamespace(path="first", identity="first-id", label="same"),
        SimpleNamespace(path="second", identity="second-id", label="same"),
    ]
    indexed_chunks = [
        [
            Chunk("src/app.py", 1, 1, "FIRST_CONTEXT" + "X" * 200),
            selected,
            Chunk("src/app.py", 3, 3, selected.text[-200:] + "FIRST_NEXT\n"),
        ],
        [
            Chunk("src/app.py", 1, 1, "SECOND_CONTEXT" + "X" * 200),
            selected,
            Chunk("src/app.py", 3, 3, selected.text[-200:] + "SECOND_NEXT\n"),
        ],
    ]
    loaded = [
        (repository, None, chunks, {})
        for repository, chunks in zip(repositories, indexed_chunks, strict=True)
    ]
    candidates = [
        Source("same", selected, "first-id"),
        Source("same", selected, "second-id"),
    ]
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search_all", lambda *_args, **_kwargs: candidates)
    monkeypatch.setattr(answer_worker, "search_all", lambda *_args, **_kwargs: candidates)
    monkeypatch.setattr(
        answer_worker,
        "iterative_search",
        lambda _question, _candidates, _generate, **kwargs: (
            kwargs["intent_progress"]("Find the UI language", ["language"], []) or candidates
        ),
    )
    prompts = []

    def generate(prompt, _model, _url, _cancellation, _timeout, **_mode):
        prompts.append(prompt)
        return json.dumps(
            {
                "claims": [
                    {
                        "text": "The UI language is supported.",
                        "references": [{"option": 2, "quote": "SECOND_CONTEXT"}],
                    }
                ],
            }
        )

    monkeypatch.setattr(answer_worker, "generate", generate)
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="What language is the UI written in?",
            method="Iterative",
            model="model",
            base_url="url",
            loaded=loaded,
            all_repositories=True,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert worker._done.wait(3)
    done, result, error = worker.outcome()
    assert done and error is None
    assert result.answer == "The UI language is supported. [2]"
    assert result.sources[1].identity == "second-id"
    options = json.loads(prompts[0].split("Evidence options (JSON):\n", 1)[1].split("\n\n", 1)[0])
    assert options[1]["text"].startswith("SECOND_CONTEXT")
    assert options[1]["text"].endswith("SECOND_NEXT")


def test_iterative_worker_rejects_a_sixth_model_call(monkeypatch):
    calls = []
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(answer_worker, "search", lambda *_args, **_kwargs: [])

    def iterative(_question, _candidates, generate, **_kwargs):
        for _ in range(6):
            generate("planning")
        return []

    def generate(*_args, **_kwargs):
        calls.append(1)
        return "{}"

    monkeypatch.setattr(answer_worker, "iterative_search", iterative)
    monkeypatch.setattr(answer_worker, "generate", generate)
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="question",
            method="Iterative",
            model="model",
            base_url="url",
            loaded=[(repository, None, [], {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert worker._done.wait(3)
    _, _, error = worker.outcome()
    assert str(error) == "Iterative search exceeded its 4-call limit."
    assert len(calls) == 4


def test_iterative_model_call_is_limited_by_remaining_budget(monkeypatch):
    class LimitedBudget:
        deadline = 10.0
        expired = False

        def __init__(self, _worker):
            pass

        def check_scope(self, _chunks):
            pass

        def check(self):
            if self.expired:
                raise IterativeDeadlineError("retrieval deadline")

    monkeypatch.setattr(answer_worker, "CancellableBudget", LimitedBudget)
    monkeypatch.setattr(answer_worker, "monotonic", lambda: 9.75)
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(answer_worker, "search", lambda *_args, **_kwargs: [])

    def generate(_prompt, _model, _url, _request, _timeout, *, overall_timeout_seconds, **_mode):
        assert overall_timeout_seconds == 0.25
        LimitedBudget.expired = True
        raise TimeoutError("model deadline")

    def iterative(_question, _candidates, generate, **_kwargs):
        return generate("initial assessment")

    monkeypatch.setattr(answer_worker, "generate", generate)
    monkeypatch.setattr(answer_worker, "iterative_search", iterative)
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="question",
            method="Iterative",
            model="model",
            base_url="url",
            loaded=[(repository, None, [], {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert worker._done.wait(3)
    _, _, error = worker.outcome()
    assert isinstance(error, IterativeDeadlineError)
    assert str(error) == "retrieval deadline"


def test_iterative_worker_retains_stop_reason_when_selection_fails(monkeypatch):
    chunk = Chunk("code.py", 1, 1, "The color is blue.")
    repository = SimpleNamespace(path="repository", identity="one", label="one")
    monkeypatch.setattr(answer_worker, "index_is_current", lambda *_args: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [chunk])
    monkeypatch.setattr(answer_worker, "search", lambda *_args, **_kwargs: [chunk])

    def iterative(
        _question, candidates, _generate, *, intent_progress, progress, stop_progress, **_
    ):
        intent_progress("Find the color", ["the color"], [])
        for round_number in range(1, 4):
            progress(round_number, [])
        stop_progress("round_limit")
        return candidates

    def fail_evaluation(*_args, **_kwargs):
        raise ValueError("selection failed")

    monkeypatch.setattr(answer_worker, "iterative_search", iterative)
    monkeypatch.setattr(answer_worker, "evaluate_evidence", fail_evaluation)
    worker = AnswerWorker(
        lambda worker: answer_worker.answer(
            worker,
            question="What color?",
            method="Iterative",
            model="model",
            base_url="url",
            loaded=[(repository, None, [chunk], {})],
            all_repositories=False,
            get_embeddings=lambda: object(),
        )
    )
    worker.start()
    assert worker._done.wait(3)
    _, _, error = worker.outcome()
    assert str(error) == "selection failed"
    snapshot = worker.snapshot()
    assert snapshot.details["stage"] == "Evaluating all evidence candidates"
    assert "third-round results were not assessed" in snapshot.details["stop_stage"]
