import json
from threading import BoundedSemaphore, Event, Thread
from types import SimpleNamespace

import pytest
from rag_repo.api import answer_worker
from rag_repo.api.answer_worker import AnswerWorker
from rag_repo.api.ollama_transport import GenerationCancelled
from rag_repo.core.agent_harness import run_agent_harness
from rag_repo.core.chunking import Chunk
from rag_repo.core.retrieval import IterativeDeadlineError, Source


def test_agent_harness_search_inspect_finish_uses_only_returned_evidence():
    decisions = iter(
        [
            '{"action":"search","query":"configuration loading"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"finish","evidence":["S1"],"insufficient_evidence":false}',
        ]
    )
    chunk = Chunk(path="config.py", start_line=10, end_line=12, text="Loaded in startup.")
    source = Source("example", chunk)
    final_prompts = []

    result = run_agent_harness(
        question="Where is configuration loaded?",
        model_decision=lambda _prompt: next(decisions),
        final_answer=lambda prompt: final_prompts.append(prompt) or "Loaded during startup. [1]",
        search=lambda _query: [source],
        check=lambda: None,
    )

    assert result.stop_reason == "answered"
    assert result.sources == [source]
    assert [item["action"] for item in result.activity] == ["Search", "Inspect", "Finish"]
    assert "Loaded in startup." in final_prompts[0]


def test_agent_followup_search_exposes_new_sources_after_first_six():
    first = [
        Source("example", Chunk(path=f"doc{n}.md", start_line=1, end_line=1, text="Unrelated."))
        for n in range(6)
    ]
    configuration = Source(
        "example",
        Chunk(path="startup.py", start_line=10, end_line=11, text="config = load_config()"),
    )
    decisions = iter(
        [
            '{"action":"search","query":"configuration"}',
            '{"action":"search","query":"load_config"}',
            '{"action":"inspect","source_id":"S7"}',
            '{"action":"finish","evidence":["S7"]}',
        ]
    )
    prompts = []

    def decide(prompt):
        prompts.append(prompt)
        return next(decisions)

    result = run_agent_harness(
        question="Where is configuration loaded?",
        model_decision=decide,
        final_answer=lambda _prompt: "Loaded in startup.py. [1]",
        search=lambda query: first if query == "configuration" else [configuration, first[0]],
        check=lambda: None,
    )

    assert result.sources == [configuration]
    assert [item["source_id"] for item in result.activity[1]["result"]] == ["S7", "S1"]
    assert "startup.py" in prompts[2]
    assert "config = load_config()" in prompts[3]
    assert result.activity[0]["result"][0]["path"] == "doc0.md"


def test_agent_empty_followup_search_does_not_report_old_sources():
    source = Source("example", Chunk(path="doc.md", start_line=1, end_line=1, text="Unrelated."))
    decisions = iter(
        [
            '{"action":"search","query":"configuration"}',
            '{"action":"search","query":"load_config"}',
            '{"action":"finish","insufficient_evidence":true}',
        ]
    )
    result = run_agent_harness(
        question="Where is configuration loaded?",
        model_decision=lambda _prompt: next(decisions),
        final_answer=lambda _prompt: pytest.fail("No grounded answer is available."),
        search=lambda query: [source] if query == "configuration" else [],
        check=lambda: None,
    )
    assert result.activity[1]["status"] == "empty"
    assert result.activity[1]["result"] == []
    assert result.activity[0]["result"][0]["source_id"] == "S1"


def test_agent_search_previews_are_bounded_before_inspection():
    text = "configuration = load_config()\n" + "x" * 1000
    source = Source("example", Chunk(path="startup.py", start_line=1, end_line=20, text=text))
    prompts = []
    decisions = iter(
        [
            '{"action":"search","query":"configuration"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"finish","evidence":["S1"]}',
        ]
    )

    def decide(prompt):
        prompts.append(prompt)
        return next(decisions)

    result = run_agent_harness(
        question="Where is configuration loaded?",
        model_decision=decide,
        final_answer=lambda _prompt: "In startup.py. [1]",
        search=lambda _query: [source],
        check=lambda: None,
    )
    preview = result.activity[0]["result"][0]["preview"]
    assert preview.startswith("configuration = load_config()")
    assert len(preview) == 300
    assert "configuration = load_config()" in prompts[1]
    assert "x" * 301 not in prompts[1]
    assert "x" * 301 in prompts[2]


def test_agent_rejects_oversized_search_before_publishing_sources():
    from rag_repo.core.agent_harness import AgentHarnessError

    events = []
    matches = [
        Source("example", Chunk(path=f"doc{n}.md", start_line=1, end_line=1, text="Unrelated."))
        for n in range(7)
    ]
    with pytest.raises(AgentHarnessError, match="too many sources"):
        run_agent_harness(
            question="Where is configuration loaded?",
            model_decision=lambda _prompt: '{"action":"search","query":"configuration"}',
            final_answer=lambda _prompt: pytest.fail("No final answer should be generated."),
            search=lambda _query: matches,
            check=lambda: None,
            event_callback=lambda activity: events.extend(activity),
        )
    assert events == []


def test_agent_harness_searches_before_reporting_insufficient_evidence():
    prompts = []
    searches = []
    decisions = iter(
        [
            '{"action":"finish","insufficient_evidence":true}',
            '{"action":"search","query":"UI frameworks"}',
            '{"action":"finish","insufficient_evidence":true}',
        ]
    )

    def decide(prompt):
        prompts.append(prompt)
        return next(decisions)

    result = run_agent_harness(
        question="What UI frameworks are used?",
        model_decision=decide,
        final_answer=lambda _prompt: pytest.fail("No answer should be generated."),
        search=lambda query: searches.append(query) or [],
        check=lambda: None,
    )

    assert searches == ["UI frameworks"]
    assert result.stop_reason == "insufficient_evidence"
    assert [item["action"] for item in result.activity] == ["Search", "Finish"]
    assert "search" in prompts[1].lower()
    assert "before" in prompts[1].lower()


def test_agent_harness_limits_corrections_for_premature_insufficient_evidence():
    from rag_repo.core.agent_harness import MAX_AGENT_MODEL_DECISION_CALLS, AgentHarnessError

    calls = []

    def decide(prompt):
        calls.append(prompt)
        return '{"action":"finish","insufficient_evidence":true}'

    with pytest.raises(AgentHarnessError, match="before.*search"):
        run_agent_harness(
            question="What UI frameworks are used?",
            model_decision=decide,
            final_answer=lambda _prompt: pytest.fail("No answer should be generated."),
            search=lambda _query: pytest.fail("The model did not request a search."),
            check=lambda: None,
        )
    assert len(calls) == MAX_AGENT_MODEL_DECISION_CALLS


@pytest.mark.parametrize("query", ["   ", "\ufeff \ufeff"])
def test_agent_harness_rejects_whitespace_only_search(query):
    from rag_repo.core.agent_harness import AgentHarnessError

    with pytest.raises(AgentHarnessError, match="search query is invalid"):
        run_agent_harness(
            question="What UI frameworks are used?",
            model_decision=lambda _prompt: json.dumps({"action": "search", "query": query}),
            final_answer=lambda _prompt: pytest.fail("No answer should be generated."),
            search=lambda _query: pytest.fail("Blank searches must not be executed."),
            check=lambda: None,
        )


def test_search_agent_decision_schema_excludes_other_actions_fields():
    import jsonschema
    from rag_repo.core.agent_harness import AGENT_DECISION_SCHEMA

    valid = [
        {"action": "search", "query": "UI framework"},
        {"action": "inspect", "source_id": "S1"},
        {"action": "finish", "evidence": ["S1"], "insufficient_evidence": False},
        {"action": "finish", "insufficient_evidence": True},
    ]
    for decision in valid:
        jsonschema.validate(decision, AGENT_DECISION_SCHEMA)
    invalid = [
        {"action": "finish", "source_id": "S1", "insufficient_evidence": True},
        {"action": "search", "query": "   "},
        {"action": "search", "query": "\ufeff \ufeff"},
    ]
    for decision in invalid:
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(decision, AGENT_DECISION_SCHEMA)


def test_general_agent_publishes_display_actions_before_finishing(monkeypatch):
    calls = []
    events = []
    decisions = iter(
        [
            '{"action":"show_code","language":"html","content":"<h1>Hello</h1>"}',
            '{"action":"show_mermaid","content":"flowchart LR\\nA --> B"}',
            '{"action":"finish","answer":"Here is your example."}',
        ]
    )

    def generate(_worker, prompt, model, base_url, timeout_seconds, **mode):
        calls.append((prompt, model, base_url, timeout_seconds, mode))
        events.append(_worker.snapshot().details["activity"])
        return next(decisions)

    monkeypatch.setattr(AnswerWorker, "generate", generate)
    worker = AnswerWorker(lambda _: None)
    result = answer_worker.answer(
        worker,
        question="Show me hello world in HTML",
        method="Agent",
        model="local-model",
        base_url="http://ollama:11434",
        loaded=[],
        all_repositories=False,
        get_embeddings=lambda: pytest.fail("Agent mode must not load embeddings."),
    )

    assert result.answer == "Here is your example."
    assert result.sources == []
    assert len(calls) == 3
    prompt, model, base_url, timeout_seconds, mode = calls[0]
    assert "Show me hello world in HTML" in prompt
    assert "no repository" in prompt.casefold()
    assert (model, base_url) == ("local-model", "http://ollama:11434")
    assert timeout_seconds > 0
    assert mode["agent_decision"] and mode["repository_free_decision"]
    assert events[0] == []
    assert events[1][0]["result"]["content"] == "<h1>Hello</h1>"
    assert events[2][1]["result"]["content"] == "flowchart LR\nA --> B"
    assert [event["action"] for event in result.details["activity"]] == [
        "Show code",
        "Show Mermaid",
        "Finish",
    ]


@pytest.mark.parametrize(
    "display, repeated_answer",
    [
        (
            {"action": "show_code", "language": "html", "content": "<h1>Hello</h1>"},
            "Here is the code:\n```html\n<h1>Hello</h1>\n```",
        ),
        (
            {"action": "show_mermaid", "content": "flowchart LR\nA --> B"},
            "Here is the diagram:\n```mermaid\nflowchart LR\nA --> B\n```",
        ),
    ],
)
def test_general_agent_corrects_fenced_finish_after_display(display, repeated_answer):
    from rag_repo.core.agent_harness import run_agent_harness

    prompts = []
    events = []
    decisions = iter(
        [
            json.dumps(display),
            json.dumps({"action": "finish", "answer": repeated_answer}),
            json.dumps({"action": "finish", "answer": "The example is shown above."}),
        ]
    )

    def decide(prompt):
        prompts.append(prompt)
        return next(decisions)

    result = run_agent_harness(
        question="Show an example.",
        model_decision=decide,
        check=lambda: None,
        event_callback=lambda current: events.append(current),
    )

    assert result.answer == "The example is shown above."
    assert len(prompts) == 3
    assert "previous" in prompts[-1].lower()
    assert "fenced" in prompts[-1].lower()
    assert len(events) == 2
    assert [event["action"] for event in result.activity] == [
        "Show code" if display["action"] == "show_code" else "Show Mermaid",
        "Finish",
    ]


def test_general_agent_fenced_finish_retries_are_bounded_and_keep_partial_output():
    from rag_repo.core.agent_harness import (
        MAX_AGENT_MODEL_DECISION_CALLS,
        AgentHarnessError,
        run_agent_harness,
    )

    events = []
    calls = []

    def decide(prompt):
        calls.append(prompt)
        if len(calls) == 1:
            return '{"action":"show_code","language":"html","content":"<h1>Hello</h1>"}'
        return json.dumps({"action": "finish", "answer": "```html\n<h1>Hello</h1>\n```"})

    with pytest.raises(AgentHarnessError, match="final answer is invalid"):
        run_agent_harness(
            question="Show HTML.",
            model_decision=decide,
            check=lambda: None,
            event_callback=lambda current: events.append(current),
        )
    assert len(calls) == MAX_AGENT_MODEL_DECISION_CALLS
    assert len(events) == 1
    assert events[0][0]["result"]["content"] == "<h1>Hello</h1>"


@pytest.mark.parametrize(
    "decision",
    [
        '{"action":"execute","content":"print(1)"}',
        '{"action":"search","query":"implementation"}',
        '{"action":"inspect","source_id":"S1"}',
        '{"action":"show_code","language":"html","content":""}',
        '{"action":"show_code","language":"<script>","content":"hello"}',
        '{"action":"finish","answer":"```python\\nprint(1)\\n```"}',
        '{"action":"finish","answer":"> ```html\\n> <h1>Hello</h1>\\n> ```"}',
        '{"action":"finish","answer":"- ```html\\n  <h1>Hello</h1>\\n  ```"}',
        '{"action":"finish","answer":"  - Example:\\n    ```html\\n    <h1>Hello</h1>\\n    ```"}',
        '{"action":"finish","answer":"According to the source [1]."}',
        '{"action":[]}',
    ],
)
def test_general_agent_rejects_invalid_actions_without_publishing_them(decision):
    from rag_repo.core.agent_harness import AgentHarnessError, run_agent_harness

    events = []
    with pytest.raises(AgentHarnessError):
        run_agent_harness(
            question="Show code",
            model_decision=lambda _prompt: decision,
            check=lambda: None,
            event_callback=lambda activity: events.extend(activity),
        )
    assert events == []


def test_general_agent_preserves_partial_events_when_tool_limit_is_reached():
    from rag_repo.core.agent_harness import AgentHarnessError, run_agent_harness

    events = []
    with pytest.raises(AgentHarnessError) as error:
        run_agent_harness(
            question="Show code",
            model_decision=lambda _prompt: '{"action":"show_code","language":"text","content":"x"}',
            check=lambda: None,
            event_callback=lambda activity: events.append(activity),
        )
    assert error.value.stop_reason == "tool_step_limit"
    assert len(events[-1]) == 4


def test_agent_harness_allows_display_only_code_and_ignores_fenced_brackets():
    source = Source("example", Chunk(path="app.py", start_line=1, end_line=1, text="items = []"))
    decisions = iter(
        ['{"action":"search","query":"items"}', '{"action":"finish","evidence":["S1"]}']
    )
    prompts = []
    answer = "Example [1]:\n```python\nprint(items[0])\n```\n```mermaid\nA[2] --> B\n```"
    result = run_agent_harness(
        question="Show sample code and a Mermaid diagram.",
        model_decision=lambda _prompt: next(decisions),
        final_answer=lambda prompt: prompts.append(prompt) or answer,
        search=lambda _query: [source],
        check=lambda: None,
    )

    assert result.answer == answer
    assert "code" in prompts[0].lower()
    assert "mermaid" in prompts[0].lower()
    assert "fenced" in prompts[0].lower()


def test_agent_harness_code_brackets_do_not_count_as_citations():
    from rag_repo.core.retrieval import NO_CITATION_WARNING

    source = Source("example", Chunk(path="app.py", start_line=1, end_line=1, text="items = []"))
    decisions = iter(
        ['{"action":"search","query":"items"}', '{"action":"finish","evidence":["S1"]}']
    )
    result = run_agent_harness(
        question="Show sample code.",
        model_decision=lambda _prompt: next(decisions),
        final_answer=lambda _prompt: "```python\nprint(items[1])\n```",
        search=lambda _query: [source],
        check=lambda: None,
    )

    assert result.answer.endswith(NO_CITATION_WARNING)


@pytest.mark.parametrize("answer", ["Use `items[1]`.", "Use ``items[`1`][1]``."])
def test_agent_harness_inline_code_brackets_do_not_count_as_citations(answer):
    from rag_repo.core.retrieval import NO_CITATION_WARNING

    source = Source("example", Chunk(path="app.py", start_line=1, end_line=1, text="items = []"))
    decisions = iter(
        ['{"action":"search","query":"items"}', '{"action":"finish","evidence":["S1"]}']
    )
    result = run_agent_harness(
        question="Show sample code.",
        model_decision=lambda _prompt: next(decisions),
        final_answer=lambda _prompt: answer,
        search=lambda _query: [source],
        check=lambda: None,
    )
    assert result.answer.endswith(NO_CITATION_WARNING)


@pytest.mark.parametrize("decision", ['{"action":[]}', None])
def test_search_agent_rejects_malformed_decision_types(decision):
    from rag_repo.core.agent_harness import AgentHarnessError

    with pytest.raises(AgentHarnessError):
        run_agent_harness(
            question="Find configuration.",
            model_decision=lambda _prompt: decision,
            final_answer=lambda _prompt: "",
            search=lambda _query: [],
            check=lambda: None,
        )


def test_agent_inspect_activity_bounds_excerpt():
    from rag_repo.core.retrieval import MAX_EXCERPT_CHARS

    source = Source("example", Chunk(path="app.py", start_line=1, end_line=1, text="x" * 10_000))
    decisions = iter(
        [
            '{"action":"search","query":"example"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"finish","insufficient_evidence":true}',
        ]
    )
    result = run_agent_harness(
        question="Find an example.",
        model_decision=lambda _prompt: next(decisions),
        final_answer=lambda _prompt: "",
        search=lambda _query: [source],
        check=lambda: None,
    )
    assert result.activity[1]["result"]["excerpt"] == "x" * MAX_EXCERPT_CHARS


def test_agent_harness_still_rejects_invalid_citations_outside_code():
    from rag_repo.core.agent_harness import AgentHarnessError

    source = Source("example", Chunk(path="app.py", start_line=1, end_line=1, text="items = []"))
    decisions = iter(
        ['{"action":"search","query":"items"}', '{"action":"finish","evidence":["S1"]}']
    )
    with pytest.raises(AgentHarnessError, match="invalid source citation"):
        run_agent_harness(
            question="Show sample code.",
            model_decision=lambda _prompt: next(decisions),
            final_answer=lambda _prompt: "Example [2]:\n~~~python\nitems[0]\n~~~",
            search=lambda _query: [source],
            check=lambda: None,
        )


def test_agent_harness_decisions_receive_inspection_results_and_remaining_budget():
    source = Source("example", Chunk(path="ui.md", start_line=1, end_line=1, text="Uses React."))
    prompts = []
    decisions = iter(
        [
            '{"action":"search","query":"UI frameworks"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"finish","evidence":["S1"]}',
        ]
    )

    def decide(prompt):
        prompts.append(prompt)
        return next(decisions)

    result = run_agent_harness(
        question="What frameworks are used in the UI?",
        model_decision=decide,
        final_answer=lambda _prompt: "React. [1]",
        search=lambda _query: [source],
        check=lambda: None,
    )

    assert result.stop_reason == "answered"
    assert "Uses React." in prompts[1]
    assert "Uses React." in prompts[2]
    assert '"source_id": "S1"' in prompts[2]
    assert "Remaining tool executions: 2" in prompts[2]
    assert '"query": "UI frameworks"' in prompts[2]


def test_agent_harness_tells_model_to_finish_after_tool_budget_is_exhausted():
    source = Source("example", Chunk(path="ui.md", start_line=1, end_line=1, text="Uses React."))
    prompts = []
    decisions = iter(
        [
            '{"action":"search","query":"UI"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"finish","evidence":["S1"]}',
        ]
    )

    def decide(prompt):
        prompts.append(prompt)
        return next(decisions)

    result = run_agent_harness(
        question="What UI framework?",
        model_decision=decide,
        final_answer=lambda _prompt: "React. [1]",
        search=lambda _query: [source],
        check=lambda: None,
    )

    assert result.stop_reason == "answered"
    assert "Remaining tool executions: 0" in prompts[-1]
    assert "choose finish" in prompts[-1]


def test_agent_harness_uses_finish_only_decision_on_last_call():
    source = Source("example", Chunk(path="ui.md", start_line=1, end_line=1, text="Uses React."))
    decisions = iter(
        [
            '{"action":"search","query":"UI"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"search","query":"framework"}',
        ]
    )
    finish_prompts = []

    def finish_decision(prompt):
        finish_prompts.append(prompt)
        return '{"action":"finish","evidence":["S1"]}'

    result = run_agent_harness(
        question="What UI framework?",
        model_decision=lambda _prompt: next(decisions),
        finish_decision=finish_decision,
        final_answer=lambda _prompt: "React. [1]",
        search=lambda _query: [source],
        check=lambda: None,
    )

    assert result.answer == "React. [1]"
    assert len(finish_prompts) == 1
    assert [item["action"] for item in result.activity] == [
        "Search",
        "Inspect",
        "Inspect",
        "Search",
        "Finish",
    ]


def test_agent_worker_requests_finish_only_schema_at_decision_limit(monkeypatch):
    chunk = Chunk(path="ui.md", start_line=1, end_line=1, text="Uses React.")
    repository = SimpleNamespace(path="repo", label="example", identity="example")
    decisions = iter(
        [
            '{"action":"search","query":"UI"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"search","query":"framework"}',
            '{"action":"finish","evidence":["S1"]}',
        ]
    )
    modes = []

    def generate(_worker, _prompt, _model, _base_url, _timeout, **mode):
        modes.append(mode)
        if mode.get("agent_decision"):
            return next(decisions)
        return "React. [1]"

    monkeypatch.setattr(AnswerWorker, "generate", generate)
    monkeypatch.setattr(answer_worker, "index_is_current", lambda _path, _metadata: True)
    monkeypatch.setattr(answer_worker, "hybrid_search", lambda *_args, **_kwargs: [chunk])
    result = answer_worker.answer(
        AnswerWorker(lambda _: None),
        question="What UI framework?",
        method="Agent",
        model="local-model",
        base_url="http://ollama:11434",
        loaded=[(repository, object(), [chunk], {})],
        all_repositories=False,
        get_embeddings=lambda: object(),
    )

    assert result.answer == "React. [1]"
    assert [mode.get("agent_finish_only", False) for mode in modes] == [
        False,
        False,
        False,
        False,
        True,
        False,
    ]


def test_agent_harness_rejects_tool_on_finish_only_decision():
    from rag_repo.core.agent_harness import AgentHarnessError

    calls = []

    def decide(_prompt):
        calls.append("decision")
        return '{"action":"finish","insufficient_evidence":true}'

    with pytest.raises(AgentHarnessError, match="decision limit") as error:
        run_agent_harness(
            question="What UI framework?",
            model_decision=decide,
            finish_decision=lambda _prompt: '{"action":"search","query":"UI"}',
            final_answer=lambda _prompt: pytest.fail("No answer should be generated."),
            search=lambda _query: pytest.fail("No tools should run on the last decision."),
            check=lambda: None,
        )
    assert len(calls) == 4
    assert error.value.stop_reason == "tool_step_limit"


@pytest.mark.parametrize(
    "last_action",
    ['{"action":"search","query":"UI"}', '{"action":"inspect","source_id":"S1"}'],
)
def test_agent_harness_rejects_tools_after_budget_is_exhausted(last_action):
    from rag_repo.core.agent_harness import AgentHarnessError

    source = Source("example", Chunk(path="ui.md", start_line=1, end_line=1, text="Uses React."))
    decisions = iter(
        [
            '{"action":"search","query":"UI"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"inspect","source_id":"S1"}',
            last_action,
        ]
    )
    searches = []
    activity = []
    with pytest.raises(AgentHarnessError) as error:
        run_agent_harness(
            question="What UI framework?",
            model_decision=lambda _prompt: next(decisions),
            final_answer=lambda _prompt: pytest.fail("No answer should be generated."),
            search=lambda query: searches.append(query) or [source],
            check=lambda: None,
            event_callback=lambda events: activity.extend(events[len(activity) :]),
        )
    assert error.value.stop_reason == "tool_step_limit"
    assert searches == ["UI"]
    assert [item["action"] for item in activity] == ["Search", "Inspect", "Inspect", "Inspect"]


def test_agent_harness_bounds_inspected_excerpt_in_decision_prompt():
    source = Source("example", Chunk(path="ui.md", start_line=1, end_line=1, text="x" * 1001))
    decisions = iter(
        [
            '{"action":"search","query":"UI"}',
            '{"action":"inspect","source_id":"S1"}',
            '{"action":"finish","evidence":["S1"]}',
        ]
    )
    prompts = []

    def decide(prompt):
        prompts.append(prompt)
        return next(decisions)

    run_agent_harness(
        question="What UI framework?",
        model_decision=decide,
        final_answer=lambda _prompt: "Answer. [1]",
        search=lambda _query: [source],
        check=lambda: None,
    )
    assert "x" * 1000 in prompts[-1]
    assert "x" * 1001 not in prompts[-1]


def test_agent_harness_rejects_cross_job_source_and_limits_tools():
    from rag_repo.core.agent_harness import AgentHarnessError

    decisions = iter(
        [
            '{"action":"inspect","source_id":"S9"}',
        ]
    )
    with pytest.raises(AgentHarnessError, match="unknown or cross-job"):
        run_agent_harness(
            question="question",
            model_decision=lambda _prompt: next(decisions),
            final_answer=lambda _prompt: "unused",
            search=lambda _query: [],
            check=lambda: None,
        )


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
