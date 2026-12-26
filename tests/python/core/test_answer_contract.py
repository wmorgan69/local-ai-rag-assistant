from dataclasses import FrozenInstanceError

import pytest
from rag_repo.core.answer_contract import AnswerContext, AnswerScope, RepositorySnapshot


def test_unified_agent_accepts_no_repository_context():
    context = AnswerContext(
        question="Question?", mode="Agent", model="model", scope=AnswerScope("none"), snapshots=()
    )
    assert context.scope.kind == "none"


def test_unified_agent_rejects_removed_general_mode():
    with pytest.raises(ValueError):
        AnswerContext(
            question="Question?",
            mode="General",
            model="model",
            scope=AnswerScope("none"),
            snapshots=(),
        )


def test_context_pins_immutable_scope_and_snapshots():
    scope = AnswerScope(kind="repository", repository_id="repo-1")
    snapshot = RepositorySnapshot(repository_id="repo-1", label="Example", generation="gen-1")
    context = AnswerContext(
        question="  Question? ", mode="Agent", model="model", scope=scope, snapshots=(snapshot,)
    )
    assert context.question == "  Question? "
    assert context.contract_version == 1
    with pytest.raises(FrozenInstanceError):
        context.scope.kind = "none"
    with pytest.raises(FrozenInstanceError):
        context.snapshots[0].generation = "other"


@pytest.mark.parametrize(
    ("mode", "scope", "snapshots"),
    [
        ("Agent", AnswerScope(kind="none"), ()),
        (
            "Agent",
            AnswerScope(kind="repository", repository_id="repo-1"),
            (RepositorySnapshot("repo-1", "Example", "gen-1"),),
        ),
        (
            "Agent",
            AnswerScope(kind="all"),
            (
                RepositorySnapshot("repo-1", "One", "gen-1"),
                RepositorySnapshot("repo-2", "Two", "gen-2"),
            ),
        ),
    ],
)
def test_context_accepts_supported_mode_scope_combinations(mode, scope, snapshots):
    context = AnswerContext(
        question="Question?", mode=mode, model="model", scope=scope, snapshots=snapshots
    )
    assert context.snapshots == snapshots


@pytest.mark.parametrize(
    ("mode", "scope", "snapshots"),
    [
        ("Agent", AnswerScope(kind="all"), ()),
        ("General", AnswerScope(kind="none"), ()),
        ("Agent", AnswerScope(kind="repository", repository_id="repo-1"), ()),
    ],
)
def test_context_rejects_invalid_mode_scope_and_snapshot_combinations(mode, scope, snapshots):
    with pytest.raises(ValueError):
        AnswerContext(
            question="Question?", mode=mode, model="model", scope=scope, snapshots=snapshots
        )


def test_logical_events_are_normalized_without_mutating_wire_events():
    from rag_repo.core.answer_contract import normalize_activity

    events = [
        {
            "sequence": 1,
            "action": "Show code",
            "status": "ready to display",
            "request": {},
            "result": {"language": "python", "content": "pass"},
        },
        {"sequence": 2, "action": "Finish", "status": "complete", "request": {}, "result": {}},
    ]
    logical = normalize_activity(events)
    assert logical[0].action == "show_code"
    assert logical[0].status == "ready_to_display"
    assert logical[0].result["evidence_ids"] == ()
    assert logical[1].status == "answered"
    assert "evidence_ids" not in events[0]["result"]
    with pytest.raises(TypeError):
        logical[0].result["content"] = "changed"
