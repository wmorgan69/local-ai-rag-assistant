"""Immutable, frontend-independent attribution for agent answer jobs."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class AnswerScope:
    kind: Literal["none", "repository", "all"]
    repository_id: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in {"none", "repository", "all"} or (self.kind == "repository") != (
            isinstance(self.repository_id, str) and bool(self.repository_id)
        ):
            raise ValueError("Invalid answer scope.")
        if self.kind != "repository" and self.repository_id is not None:
            raise ValueError("Invalid answer scope.")


@dataclass(frozen=True)
class RepositorySnapshot:
    repository_id: str
    label: str
    generation: str

    def __post_init__(self) -> None:
        if not all(
            isinstance(value, str) and value
            for value in (self.repository_id, self.label, self.generation)
        ):
            raise ValueError("Invalid repository snapshot.")


@dataclass(frozen=True)
class AnswerContext:
    question: str
    mode: Literal["Agent"]
    model: str
    scope: AnswerScope
    snapshots: tuple[RepositorySnapshot, ...]
    contract_version: Literal[1] = field(default=1, init=False)

    def __post_init__(self) -> None:
        if (
            not isinstance(self.question, str)
            or not self.question.strip()
            or len(self.question) > 2000
            or not isinstance(self.model, str)
            or not self.model.strip()
            or self.mode != "Agent"
            or not isinstance(self.scope, AnswerScope)
            or not isinstance(self.snapshots, tuple)
            or any(not isinstance(item, RepositorySnapshot) for item in self.snapshots)
        ):
            raise ValueError("Invalid answer context.")
        ids = tuple(item.repository_id for item in self.snapshots)
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate repository snapshots.")
        if self.scope.kind == "none":
            valid = not ids
        elif self.scope.kind == "repository":
            valid = ids == (self.scope.repository_id,)
        else:
            valid = bool(ids)
        if not valid:
            raise ValueError("Invalid answer scope or snapshots.")


@dataclass(frozen=True)
class FrozenFields(Mapping[str, Any]):
    """A recursively immutable mapping that can be copied with worker snapshots."""

    entries: tuple[tuple[str, Any], ...]

    def __getitem__(self, key: str) -> Any:
        for name, value in self.entries:
            if name == key:
                return value
        raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return (name for name, _ in self.entries)

    def __len__(self) -> int:
        return len(self.entries)


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return FrozenFields(tuple((key, _freeze(item)) for key, item in value.items()))
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


@dataclass(frozen=True)
class AnswerActivity:
    sequence: int
    action: Literal["search", "inspect", "show_code", "show_mermaid", "finish"]
    status: str
    request: FrozenFields
    result: Any


@dataclass(frozen=True)
class LogicalAnswerProgress:
    completeness: Literal["complete", "reduced", "unavailable"]
    activity: tuple[AnswerActivity, ...]

    def __post_init__(self) -> None:
        if self.completeness not in {"complete", "reduced", "unavailable"}:
            raise ValueError("Invalid progress completeness.")
        if not isinstance(self.activity, tuple) or any(
            not isinstance(event, AnswerActivity) for event in self.activity
        ):
            raise ValueError("Invalid logical activity.")
        sequences = tuple(event.sequence for event in self.activity)
        if any(type(sequence) is not int or sequence <= 0 for sequence in sequences) or any(
            current <= previous for previous, current in zip(sequences, sequences[1:])
        ):
            raise ValueError("Activity sequence values must be positive and increasing.")
        if self.completeness == "unavailable" and self.activity:
            raise ValueError("Unavailable progress cannot contain activity.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "completeness": self.completeness,
            "activity": [
                {
                    "sequence": event.sequence,
                    "action": event.action,
                    "status": event.status,
                    "request": _thaw(event.request),
                    "result": _thaw(event.result),
                }
                for event in self.activity
            ],
        }

    def bounded(self, *, max_bytes: int) -> LogicalAnswerProgress:
        if type(max_bytes) is not int or max_bytes < 1:
            raise ValueError("The progress byte limit must be a positive integer.")
        unavailable = LogicalAnswerProgress(completeness="unavailable", activity=())
        unavailable_bytes = len(
            json.dumps(unavailable.to_dict(), ensure_ascii=False).encode("utf-8")
        )
        if max_bytes < unavailable_bytes:
            raise ValueError("The progress byte limit cannot fit its completeness marker.")
        if self.completeness == "unavailable":
            return self
        if len(json.dumps(self.to_dict(), ensure_ascii=False).encode("utf-8")) <= max_bytes:
            return self

        reduced = LogicalAnswerProgress(
            completeness="reduced",
            activity=tuple(
                AnswerActivity(
                    sequence=event.sequence,
                    action=event.action,
                    status=event.status,
                    request=FrozenFields(()),
                    result=FrozenFields(()),
                )
                for event in self.activity
            ),
        )
        if len(json.dumps(reduced.to_dict(), ensure_ascii=False).encode("utf-8")) <= max_bytes:
            return reduced
        return unavailable


def normalize_activity(events: list[dict[str, Any]]) -> tuple[AnswerActivity, ...]:
    actions = {
        "Search": "search",
        "Inspect": "inspect",
        "Show code": "show_code",
        "Show Mermaid": "show_mermaid",
        "Finish": "finish",
    }
    normalized = []
    previous_sequence = 0
    for position, event in enumerate(events, 1):
        sequence = event.get("sequence", position)
        if type(sequence) is not int or sequence <= previous_sequence:
            raise ValueError("Activity sequence values must be positive and increasing.")
        previous_sequence = sequence
        action = actions[event["action"]]
        status = event["status"].replace(" ", "_")
        if action == "finish" and status == "complete":
            status = "answered"
        result = event["result"]
        if action in {"show_code", "show_mermaid"}:
            result = {"evidence_ids": [], **result}
        normalized.append(
            AnswerActivity(
                sequence=sequence,
                action=action,
                status=status,
                request=_freeze(event["request"]),
                result=_freeze(result),
            )
        )
    return tuple(normalized)


@dataclass(frozen=True)
class AnswerSource:
    evidence_id: str
    citation_number: int
    repository_id: str
    repository: str
    path: str
    start_line: int
    end_line: int
    excerpt: str


@dataclass(frozen=True)
class LogicalAnswerResult:
    context: AnswerContext
    outcome: Literal[
        "answered", "insufficient_evidence", "tool_step_limit", "timed_out", "cancelled", "failed"
    ]
    answer: str | None
    sources: tuple[AnswerSource, ...]
    activity: tuple[AnswerActivity, ...]
    timings: FrozenFields
    partial: bool
    error: FrozenFields | None = None
    contract_version: Literal[1] = field(default=1, init=False)

    def to_dict(self) -> dict[str, Any]:
        scope = {"kind": self.context.scope.kind}
        if self.context.scope.repository_id is not None:
            scope["repository_id"] = self.context.scope.repository_id
        return {
            "contract_version": self.contract_version,
            "context": {
                "contract_version": self.context.contract_version,
                "question": self.context.question,
                "mode": self.context.mode,
                "model": self.context.model,
                "scope": scope,
                "snapshots": [
                    {
                        "repository_id": snapshot.repository_id,
                        "label": snapshot.label,
                        "generation": snapshot.generation,
                    }
                    for snapshot in self.context.snapshots
                ],
            },
            "outcome": self.outcome,
            "answer": self.answer,
            "sources": [
                {
                    "evidence_id": source.evidence_id,
                    "citation_number": source.citation_number,
                    "repository_id": source.repository_id,
                    "repository": source.repository,
                    "path": source.path,
                    "start_line": source.start_line,
                    "end_line": source.end_line,
                    "excerpt": source.excerpt,
                }
                for source in self.sources
            ],
            "activity": [
                {
                    "sequence": event.sequence,
                    "action": event.action,
                    "status": event.status,
                    "request": _thaw(event.request),
                    "result": _thaw(event.result),
                }
                for event in self.activity
            ],
            "timings": _thaw(self.timings),
            "partial": self.partial,
            "error": _thaw(self.error) if self.error is not None else None,
        }
