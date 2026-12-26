import json

import jsonschema
import pytest
from rag_repo.core.agent_harness import AgentHarnessError, run_agent_harness
from rag_repo.core.chunking import Chunk
from rag_repo.core.retrieval import NO_CITATION_WARNING, Source


def sources(count=2):
    return [
        Source("repo", Chunk(path=f"{n}.py", start_line=1, end_line=1, text=f"evidence {n}"))
        for n in range(1, count + 1)
    ]


def run(decisions, *, matches=None, answer="Grounded [1]", events=None, **kwargs):
    replies = iter(json.dumps(item) for item in decisions)
    return run_agent_harness(
        question="Show the implementation",
        model_decision=lambda _prompt: next(replies),
        final_answer=lambda _prompt: answer,
        search=lambda _query: sources() if matches is None else matches,
        check=lambda: None,
        event_callback=(lambda activity: events.append(activity)) if events is not None else None,
        **kwargs,
    )


SEARCH = {"action": "search", "query": "implementation"}
CODE = {"action": "show_code", "language": "python", "content": "print(1)", "evidence_ids": ["S1"]}
MERMAID = {"action": "show_mermaid", "content": "flowchart LR\nA --> B", "evidence_ids": ["S2"]}
FINISH = {"action": "finish", "evidence": ["S2"]}


def test_schemas_allow_only_scoped_display_and_finish_actions():
    from rag_repo.core.agent_harness import (
        AGENT_DECISION_SCHEMA,
        AGENT_FINISH_DECISION_SCHEMA,
    )

    for decision in (SEARCH, CODE, MERMAID, FINISH):
        jsonschema.validate(decision, AGENT_DECISION_SCHEMA)
    jsonschema.validate(FINISH, AGENT_FINISH_DECISION_SCHEMA)
    for decision in (CODE, MERMAID, SEARCH):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(decision, AGENT_FINISH_DECISION_SCHEMA)
    for decision in ({**CODE, "evidence_ids": []}, {**MERMAID, "evidence_ids": ["S0"]}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(decision, AGENT_DECISION_SCHEMA)


def test_display_evidence_is_in_final_prompt_and_sources_even_if_finish_omits_it():
    prompts = []
    events = []
    decisions = iter(json.dumps(item) for item in (SEARCH, CODE, MERMAID, FINISH))
    result = run_agent_harness(
        question="Show the implementation",
        model_decision=lambda _prompt: next(decisions),
        final_answer=lambda prompt: prompts.append(prompt) or "See [1] and [2].",
        search=lambda _query: sources(),
        check=lambda: None,
        event_callback=lambda activity: events.append(activity),
    )
    assert result.sources == sources()
    assert "evidence 1" in prompts[0] and "evidence 2" in prompts[0]
    assert [event["action"] for event in result.activity] == [
        "Search",
        "Show code",
        "Show Mermaid",
        "Finish",
    ]
    assert result.activity[1]["result"] == {
        "content": "print(1)",
        "language": "python",
        "evidence_ids": ["S1"],
    }
    assert result.activity[2]["result"]["evidence_ids"] == ["S2"]
    assert events[-1] == result.activity


@pytest.mark.parametrize(
    "display",
    [
        {**CODE, "evidence_ids": []},
        {**CODE, "evidence_ids": ["S3"]},
        {**CODE, "evidence_ids": "S1"},
        {**CODE, "content": ""},
        {**CODE, "language": "<script>"},
        {**CODE, "content": "x" * 4097},
        {**MERMAID, "content": "é" * 2049},
        {**CODE, "content": "\ud800"},
        {**MERMAID, "extra": "no"},
    ],
)
def test_invalid_display_is_never_published(display):
    events = []
    with pytest.raises(AgentHarnessError):
        run([SEARCH, display], events=events)
    assert [event["action"] for event in events[-1]] == ["Search"]


def test_finish_union_cannot_exceed_six_sources():
    events = []
    first = sources(6)
    second = [Source("repo", Chunk(path="7.py", start_line=1, end_line=1, text="evidence 7"))]
    decisions = iter(
        json.dumps(item)
        for item in (
            SEARCH,
            {**CODE, "evidence_ids": [f"S{n}" for n in range(1, 7)]},
            {"action": "search", "query": "more"},
            {"action": "finish", "evidence": ["S7"]},
        )
    )
    searches = iter([first, second])
    with pytest.raises(AgentHarnessError, match="too many"):
        run_agent_harness(
            question="Show code",
            model_decision=lambda _prompt: next(decisions),
            final_answer=lambda _prompt: pytest.fail("No answer should be generated."),
            search=lambda _query: next(searches),
            check=lambda: None,
            event_callback=lambda activity: events.append(activity),
        )
    assert [item["action"] for item in events[-1]] == ["Search", "Show code", "Search"]


def test_display_union_cannot_exceed_six_sources():
    events = []
    decisions = iter(
        json.dumps(item)
        for item in (
            SEARCH,
            {**CODE, "evidence_ids": [f"S{n}" for n in range(1, 7)]},
            {"action": "search", "query": "more"},
            {**MERMAID, "evidence_ids": ["S7"]},
        )
    )
    searches = iter([sources(6), [Source("repo", Chunk("7.py", 1, 1, "evidence 7"))]])
    with pytest.raises(AgentHarnessError, match="too many"):
        run_agent_harness(
            question="Show diagram",
            model_decision=lambda _prompt: next(decisions),
            final_answer=lambda _prompt: pytest.fail("No answer should be generated."),
            search=lambda _query: next(searches),
            check=lambda: None,
            event_callback=lambda activity: events.append(activity),
        )
    assert [item["action"] for item in events[-1]] == ["Search", "Show code", "Search"]


def test_shared_tool_budget_preserves_partial_displays():
    events = []
    with pytest.raises(AgentHarnessError) as error:
        run([SEARCH, CODE, CODE, CODE, CODE], events=events)
    assert error.value.stop_reason == "tool_step_limit"
    assert [event["action"] for event in events[-1]] == [
        "Search",
        "Show code",
        "Show code",
        "Show code",
    ]


def test_insufficient_evidence_requires_search():
    result = run(
        [
            {"action": "finish", "insufficient_evidence": True},
            SEARCH,
            {"action": "finish", "insufficient_evidence": True},
        ],
        matches=[],
    )
    assert result.stop_reason == "insufficient_evidence"
    assert result.sources == []
    assert [event["action"] for event in result.activity] == ["Search", "Finish"]


def test_insufficient_evidence_after_display_is_incomplete():
    events = []
    with pytest.raises(AgentHarnessError, match="display"):
        run([SEARCH, CODE, {"action": "finish", "insufficient_evidence": True}], events=events)
    assert [event["action"] for event in events[-1]] == ["Search", "Show code"]


def test_unknown_final_citation_fails_and_keeps_partial_display():
    events = []
    with pytest.raises(AgentHarnessError, match="invalid source citation"):
        run([SEARCH, CODE, FINISH], answer="Unsupported [3]", events=events)
    assert any(item["action"] == "Show code" for item in events[-1])
    assert all(item["action"] != "Finish" for item in events[-1])


def test_uncited_final_answer_retains_agent_warning():
    result = run([SEARCH, CODE, FINISH], answer="An uncited explanation.")
    assert NO_CITATION_WARNING in result.answer
    assert result.sources == sources()


def test_last_decision_must_finish_even_if_fewer_than_four_tools_were_used():
    events = []
    with pytest.raises(AgentHarnessError) as error:
        run(
            [
                {"action": "finish", "insufficient_evidence": True},
                {"action": "finish", "insufficient_evidence": True},
                {"action": "finish", "insufficient_evidence": True},
                SEARCH,
                CODE,
            ],
            events=events,
        )
    assert error.value.stop_reason == "tool_step_limit"
    assert [event["action"] for event in events[-1]] == ["Search"]


def test_display_requires_job_local_search_evidence():
    with pytest.raises(AgentHarnessError, match="display evidence"):
        run([CODE])


def test_cancellation_after_search_does_not_publish_search_or_display():
    events = []
    cancelled = False

    def search(_query):
        nonlocal cancelled
        cancelled = True
        return sources()

    def check():
        if cancelled:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        run_agent_harness(
            question="Show code",
            model_decision=lambda _prompt: json.dumps(SEARCH),
            final_answer=lambda _prompt: pytest.fail("No answer should be generated."),
            search=search,
            check=check,
            event_callback=lambda activity: events.append(activity),
        )
    assert events == []


def test_cancellation_during_search_is_not_reported_as_search_failure():
    class Cancelled(RuntimeError):
        pass

    cancelled = False
    events = []

    def check():
        if cancelled:
            raise Cancelled("cancelled")

    def search(_query):
        nonlocal cancelled
        cancelled = True
        check()
        return []

    with pytest.raises(Cancelled):
        run_agent_harness(
            question="Search",
            model_decision=lambda _prompt: json.dumps(SEARCH),
            final_answer=lambda _prompt: "No answer",
            search=search,
            check=check,
            event_callback=events.append,
        )
    assert events == []


def test_search_failure_logs_category_without_private_exception_details(caplog):
    def search(_query):
        raise RuntimeError("private query and repository path")

    with pytest.raises(AgentHarnessError, match="Repository search failed"):
        run_agent_harness(
            question="Search",
            model_decision=lambda _prompt: json.dumps(SEARCH),
            final_answer=lambda _prompt: "No answer",
            search=search,
            check=lambda: None,
        )
    assert "RuntimeError" in caplog.text
    assert "private query" not in caplog.text


def test_finish_only_callback_receives_last_decision():
    prompts = []
    result = run(
        [SEARCH, CODE, MERMAID, {"action": "inspect", "source_id": "S1"}],
        finish_decision=lambda prompt: prompts.append(prompt) or json.dumps(FINISH),
    )
    assert len(prompts) == 1
    assert "Evidence already associated with displays" in prompts[0]
    assert result.sources == sources()


def test_agent_exposes_display_actions_with_scoped_evidence():
    result = run([SEARCH, CODE, {"action": "finish", "evidence": ["S1"]}])
    assert result.activity[1]["result"]["evidence_ids"] == ["S1"]
    assert result.sources == sources()[:1]
