import json
import os
import sqlite3
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
from rag_ui import chat_history


def example_turn():
    source = SimpleNamespace(
        repository="sample-repository",
        identity="repo-123",
        chunk=SimpleNamespace(
            path="src/example.py",
            start_line=4,
            end_line=5,
            text="def answer():\n    return 42",
        ),
    )
    return {
        "id": 3,
        "question": "How does this work?",
        "method": "Hybrid",
        "model": "local-model",
        "scope": "sample-repository",
        "scope_key": ("repositories", ("repo-123",)),
        "generations": [("repo-123", "generation-1")],
        "outcome": "answered",
        "error": None,
        "discarded": False,
        "details": {"steps": [{"action": "search"}]},
        "timings": {"total_seconds": 1.25},
        "display": {
            "last_answer": (
                "sample-repository",
                "Hybrid",
                "local-model",
                "How does this work?",
                "It returns 42. [1]",
                [source],
            ),
            "last_answer_scope_key": ("repositories", ("repo-123",)),
        },
    }


def iterative_turn():
    turn = example_turn()
    turn["method"] = "Iterative"
    turn["display"].update(
        {
            "last_iterative_details": {
                "model_calls": 1,
                "rounds": [[1, ["configuration"]]],
                "stage": "Completed",
                "objective": "Find the configuration",
                "required": ["setting"],
                "distinctions": [],
                "gaps": None,
                "candidate_assessments": [
                    {"source": 1, "supports": True, "reason": "Relevant", "quotes": []}
                ],
            },
            "last_iterative_evidence": [1],
            "last_iterative_incomplete_lines": [],
        }
    )
    return turn


@pytest.fixture
def private_database(tmp_path, monkeypatch):
    if os.name == "nt":
        monkeypatch.delenv("RAG_CHAT_HISTORY_PATH", raising=False)
        monkeypatch.setattr(
            chat_history, "_windows_local_app_data", lambda: tmp_path / "local-app-data"
        )
        return chat_history.default_history_path()
    return tmp_path / "private" / "history.sqlite3"


def test_saved_chat_round_trip_preserves_captured_turn_and_source(private_database):
    database = private_database
    turn = example_turn()

    summary = chat_history.save_conversation("chat-1", "How does this work?", [turn], database)

    assert summary["turn_count"] == 1
    assert chat_history.list_conversations(database)[0]["id"] == "chat-1"
    restored = chat_history.load_conversation("chat-1", database)
    assert restored["title"] == "How does this work?"
    assert restored["turns"][0]["scope_key"] == ("repositories", ("repo-123",))
    assert restored["turns"][0]["generations"] == [("repo-123", "generation-1")]
    scope, method, model, question, answer, sources = restored["turns"][0]["display"]["last_answer"]
    assert (scope, method, model, question, answer) == (
        "sample-repository",
        "Hybrid",
        "local-model",
        "How does this work?",
        "It returns 42. [1]",
    )
    assert sources[0].repository == "sample-repository"
    assert sources[0].identity == "repo-123"
    assert sources[0].chunk.path == "src/example.py"
    assert (sources[0].chunk.start_line, sources[0].chunk.end_line) == (4, 5)
    assert sources[0].chunk.text == "def answer():\n    return 42"


def test_iterative_turn_with_valid_details_restores(private_database):
    database = private_database
    chat_history.save_conversation("chat-1", "Question", [iterative_turn()], database)

    restored = chat_history.load_conversation("chat-1", database)

    assert restored["turns"][0]["display"]["last_iterative_details"]["model_calls"] == 1


def test_failed_iterative_turn_with_valid_details_restores(private_database):
    turn = iterative_turn()
    turn["details"] = turn["display"]["last_iterative_details"]
    turn["display"] = {}
    turn["outcome"] = "failed"
    turn["error"] = "Request failed."
    chat_history.save_conversation("chat-1", "Question", [turn], private_database)

    restored = chat_history.load_conversation("chat-1", private_database)

    assert restored["turns"][0]["details"]["model_calls"] == 1


def test_failed_iterative_turn_without_progress_details_restores(private_database):
    turn = iterative_turn()
    turn["details"] = {}
    turn["display"] = {}
    turn["outcome"] = "failed"
    turn["error"] = "Request failed."
    chat_history.save_conversation("chat-1", "Question", [turn], private_database)

    restored = chat_history.load_conversation("chat-1", private_database)

    assert restored["turns"][0]["details"] == {}


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
def test_malformed_non_answered_iterative_turn_is_corrupt_and_deletable(private_database, outcome):
    database = private_database
    turn = iterative_turn()
    turn["details"] = {"model_calls": "invalid"}
    turn["display"] = {}
    turn["outcome"] = outcome
    turn["error"] = "Request failed." if outcome == "failed" else None
    chat_history.save_conversation("chat-1", "Question", [example_turn()], database)
    with chat_history._connect(database) as connection:
        connection.execute(
            "UPDATE conversations SET turns = ? WHERE id = ?",
            (json.dumps([chat_history._encode_turn(turn)]), "chat-1"),
        )

    summary = chat_history.list_conversations(database)[0]

    assert summary["corrupt"]
    assert summary["turn_count"] is None
    with pytest.raises(chat_history.ChatHistoryError, match="saved conversation"):
        chat_history.load_conversation("chat-1", database)
    assert chat_history.delete_conversation("chat-1", database)


def test_agent_turn_with_unhashable_activity_action_is_corrupt_and_deletable(private_database):
    database = private_database
    turn = example_turn()
    turn["method"] = "Agent"
    turn["display"]["last_answer"] = (
        "sample-repository",
        "Agent",
        "local-model",
        "How does this work?",
        "It returns 42. [1]",
        [],
    )
    turn["display"]["last_agent_output_details"] = {
        "activity": [{"sequence": 1, "action": [], "status": "complete"}]
    }
    chat_history.save_conversation("chat-1", "Question", [example_turn()], database)
    with chat_history._connect(database) as connection:
        connection.execute(
            "UPDATE conversations SET turns = ? WHERE id = ?",
            (json.dumps([chat_history._encode_turn(turn)]), "chat-1"),
        )

    summary = chat_history.list_conversations(database)[0]

    assert summary["corrupt"]
    assert summary["turn_count"] is None
    with pytest.raises(chat_history.ChatHistoryError, match="saved conversation"):
        chat_history.load_conversation("chat-1", database)
    assert chat_history.delete_conversation("chat-1", database)


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
def test_non_answered_agent_turn_with_unhashable_activity_action_is_corrupt(
    private_database, outcome
):
    database = private_database
    turn = example_turn()
    turn["method"] = "Agent"
    turn["outcome"] = outcome
    turn["error"] = "Request failed." if outcome == "failed" else None
    turn["details"] = {"activity": [{"sequence": 1, "action": [], "status": "complete"}]}
    turn["display"] = {}
    chat_history.save_conversation("chat-1", "Question", [example_turn()], database)
    with chat_history._connect(database) as connection:
        connection.execute(
            "UPDATE conversations SET turns = ? WHERE id = ?",
            (json.dumps([chat_history._encode_turn(turn)]), "chat-1"),
        )

    summary = chat_history.list_conversations(database)[0]

    assert summary["corrupt"]
    assert summary["turn_count"] is None


def test_existing_chat_history_schema_migrates_without_losing_rows(private_database):
    database = private_database
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    created_at = "2025-01-01T00:00:00+00:00"
    turns = json.dumps([chat_history._encode_turn(example_turn())])
    with sqlite3.connect(database) as connection:
        connection.execute(
            """
            CREATE TABLE conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                turns TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO conversations (id, title, created_at, updated_at, turns)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("legacy-chat", "Legacy title", created_at, created_at, turns),
        )

    conversations = chat_history.list_conversations(database)
    assert conversations == [
        {
            "id": "legacy-chat",
            "title": "Legacy title",
            "created_at": created_at,
            "updated_at": created_at,
            "revision": 0,
            "turn_count": 1,
            "corrupt": False,
        }
    ]
    restored = chat_history.load_conversation("legacy-chat", database)
    assert restored["title"] == "Legacy title"
    assert restored["turns"][0]["question"] == "How does this work?"
    with chat_history._connect(database, create=False) as connection:
        assert any(
            column["name"] == "revision"
            for column in connection.execute("PRAGMA table_info(conversations)")
        )
    assert chat_history.delete_conversation("legacy-chat", database)
    assert chat_history.list_conversations(database) == []


def test_list_is_opt_in_and_store_files_are_private(private_database):
    database = private_database

    assert chat_history.list_conversations(database) == []
    assert not chat_history.delete_conversation("missing", database)
    assert not database.exists()

    chat_history.save_conversation("chat-1", "Question", [example_turn()], database)

    if os.name != "nt":
        assert stat.S_IMODE(database.parent.stat().st_mode) == 0o700
        assert stat.S_IMODE(database.stat().st_mode) == 0o600


def test_saved_chat_limit_requires_user_deletion_instead_of_eviction(private_database, monkeypatch):
    database = private_database
    monkeypatch.setattr(chat_history, "MAX_SAVED_CONVERSATIONS", 1)
    chat_history.save_conversation("chat-1", "First", [example_turn()], database)

    with pytest.raises(chat_history.ChatHistoryLimitError):
        chat_history.save_conversation("chat-2", "Second", [example_turn()], database)

    assert [item["id"] for item in chat_history.list_conversations(database)] == ["chat-1"]


def test_update_does_not_recreate_a_conversation_deleted_in_another_session(private_database):
    database = private_database
    saved = chat_history.save_conversation("chat-1", "First", [example_turn()], database)
    assert chat_history.delete_conversation("chat-1", database)

    with pytest.raises(chat_history.ChatHistoryNotFoundError):
        chat_history.update_conversation(
            "chat-1",
            "First",
            [example_turn()],
            expected_revision=saved["revision"],
            path=database,
        )

    assert chat_history.list_conversations(database) == []


def test_update_rejects_a_transcript_changed_in_another_session(private_database):
    database = private_database
    first = chat_history.save_conversation("chat-1", "First", [example_turn()], database)
    second = chat_history.update_conversation(
        "chat-1",
        "Second",
        [example_turn()],
        expected_revision=first["revision"],
        path=database,
    )

    with pytest.raises(chat_history.ChatHistoryConflictError):
        chat_history.update_conversation(
            "chat-1",
            "Stale",
            [example_turn()],
            expected_revision=first["revision"],
            path=database,
        )

    assert chat_history.load_conversation("chat-1", database)["title"] == "Second"
    assert second["revision"] == first["revision"] + 1


def test_save_does_not_overwrite_a_conversation_with_the_same_id(private_database):
    database = private_database
    chat_history.save_conversation("chat-1", "Original", [example_turn()], database)

    with pytest.raises(chat_history.ChatHistoryConflictError):
        chat_history.save_conversation("chat-1", "Replacement", [example_turn()], database)

    assert chat_history.load_conversation("chat-1", database)["title"] == "Original"


def test_delete_and_clear_history_only_remove_saved_copies(private_database):
    database = private_database
    chat_history.save_conversation("chat-1", "First", [example_turn()], database)
    chat_history.save_conversation("chat-2", "Second", [example_turn()], database)

    assert chat_history.delete_conversation("chat-1", database)
    assert not chat_history.delete_conversation("chat-1", database)
    assert chat_history.clear_history(database) == 1
    assert chat_history.list_conversations(database) == []


def test_corrupt_saved_payload_is_reported_without_executing_it(private_database):
    database = private_database
    chat_history.save_conversation("chat-1", "Question", [example_turn()], database)
    with chat_history._connect(database) as connection:
        connection.execute(
            "UPDATE conversations SET turns = ? WHERE id = ?",
            ("not-json", "chat-1"),
        )

    with pytest.raises(chat_history.ChatHistoryError, match="saved conversation"):
        chat_history.load_conversation("chat-1", database)
    summary = chat_history.list_conversations(database)[0]
    assert summary["corrupt"]
    assert summary["turn_count"] is None
    assert chat_history.delete_conversation("chat-1", database)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("turn", {}),
        ("generations", [1]),
        ("outcome", []),
        ("scope_key", []),
        ("timings", {"Total": "bad"}),
        ("last_answer_scope_key", []),
        ("last_question_timing_request", 1),
        ("last_answer_generations", [1]),
        ("iterative_details", {}),
        ("iterative_evidence", [0]),
    ],
)
def test_malformed_saved_turn_is_reported_as_corrupt_and_remains_deletable(
    private_database, field, value
):
    database = private_database
    chat_history.save_conversation("chat-1", "Question", [example_turn()], database)
    if field == "turn":
        payload = [{}]
    elif field.startswith("iterative_"):
        turn = chat_history._encode_turn(iterative_turn())
        display_field = {
            "iterative_details": "last_iterative_details",
            "iterative_evidence": "last_iterative_evidence",
        }[field]
        turn["display"][display_field] = value
        payload = [turn]
    else:
        turn = chat_history._encode_turn(example_turn())
        if field in {
            "last_answer_generations",
            "last_answer_scope_key",
            "last_question_timing_request",
        }:
            turn["display"][field] = value
        else:
            turn[field] = value
        payload = [turn]
    with chat_history._connect(database) as connection:
        connection.execute(
            "UPDATE conversations SET turns = ? WHERE id = ?",
            (json.dumps(payload), "chat-1"),
        )

    summary = chat_history.list_conversations(database)[0]

    assert summary["corrupt"]
    assert summary["turn_count"] is None
    with pytest.raises(chat_history.ChatHistoryError, match="saved conversation"):
        chat_history.load_conversation("chat-1", database)
    assert chat_history.delete_conversation("chat-1", database)


def test_windows_history_rejects_path_outside_local_app_data(tmp_path, monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows storage-path validation is platform-specific.")
    monkeypatch.setattr(
        chat_history, "_windows_local_app_data", lambda: tmp_path / "local-app-data"
    )
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "attacker-selected-path"))
    monkeypatch.setenv("RAG_CHAT_HISTORY_PATH", str(tmp_path / "other" / "history.sqlite3"))

    with pytest.raises(chat_history.ChatHistoryError, match="current user's LocalAppData"):
        chat_history.default_history_path()


def test_windows_history_rejects_reparse_point_in_path(monkeypatch, tmp_path):
    if os.name != "nt":
        pytest.skip("Windows reparse-point validation is platform-specific.")
    directory = tmp_path / "history"
    directory.mkdir()
    original_lstat = Path.lstat

    def reparse_lstat(path, *args, **kwargs):
        result = original_lstat(path, *args, **kwargs)
        if path == directory:
            return SimpleNamespace(st_file_attributes=0x400)
        return result

    monkeypatch.setattr(Path, "lstat", reparse_lstat)

    with pytest.raises(chat_history.ChatHistoryError, match="symbolic link or junction"):
        chat_history._ensure_no_windows_reparse_points(directory / "history.sqlite3")


def test_windows_history_rejects_a_mapped_network_drive(monkeypatch, tmp_path):
    if os.name != "nt":
        pytest.skip("Windows drive validation is platform-specific.")
    monkeypatch.setattr(chat_history, "_windows_drive_type", lambda _root: 4)

    with pytest.raises(chat_history.ChatHistoryError, match="local Windows drive"):
        chat_history._ensure_windows_local_drive(tmp_path)


def test_windows_history_rejects_reparse_point_sqlite_sidecar(private_database, monkeypatch):
    if os.name != "nt":
        pytest.skip("Windows reparse-point validation is platform-specific.")
    database = private_database
    chat_history.save_conversation("chat-1", "Question", [example_turn()], database)
    sidecar = Path(f"{database}-wal")
    original_lstat = Path.lstat

    def reparse_lstat(path, *args, **kwargs):
        if path == sidecar:
            return SimpleNamespace(st_file_attributes=0x400)
        return original_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", reparse_lstat)

    with pytest.raises(chat_history.ChatHistoryError, match="symbolic link or junction"):
        chat_history.list_conversations(database)


def test_chat_history_size_limit_rejects_an_oversized_transcript(private_database, monkeypatch):
    database = private_database
    monkeypatch.setattr(chat_history, "MAX_SAVED_CHAT_BYTES", 100)

    with pytest.raises(chat_history.ChatHistoryError, match="local history limit"):
        chat_history.save_conversation("chat-1", "Large", [example_turn()], database)

    assert chat_history.list_conversations(database) == []


def test_shared_directory_permissions_are_not_changed(tmp_path):
    if os.name == "nt":
        pytest.skip("POSIX permission validation is not available on Windows.")
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o755)

    with pytest.raises(chat_history.ChatHistoryError, match="must be private"):
        chat_history.save_conversation(
            "chat-1", "Question", [example_turn()], shared / "history.db"
        )

    assert stat.S_IMODE(shared.stat().st_mode) == 0o755


def test_unreadable_database_file_can_be_removed_explicitly(private_database):
    database = private_database
    database.parent.mkdir(mode=0o700, parents=True)
    database.write_bytes(b"not a SQLite database")

    with pytest.raises(chat_history.ChatHistoryError, match="Could not access local chat history"):
        chat_history.list_conversations(database)

    assert chat_history.remove_history_store(database)
    assert not database.exists()
