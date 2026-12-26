"""Opt-in, local-only persistence for displayed chat transcripts."""

import json
import math
import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

MAX_CHAT_TURNS = 20
MAX_SAVED_CONVERSATIONS = 50
MAX_SAVED_CHAT_BYTES = 2 * 1024 * 1024
MAX_TITLE_CHARS = 80


class ChatHistoryError(RuntimeError):
    """A local chat-history operation failed."""


class ChatHistoryLimitError(ChatHistoryError):
    """The saved-chat limit has been reached."""


class ChatHistoryNotFoundError(ChatHistoryError):
    """A saved conversation was deleted before it could be updated."""


class ChatHistoryConflictError(ChatHistoryError):
    """A saved conversation changed after it was opened."""


def _windows_drive_type(root: str) -> int:
    import ctypes

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_drive_type = kernel32.GetDriveTypeW
        get_drive_type.argtypes = [ctypes.c_wchar_p]
        get_drive_type.restype = ctypes.c_uint32
        return get_drive_type(root)
    except (AttributeError, OSError) as exc:
        raise ChatHistoryError("Could not verify the local chat-history drive.") from exc


def _ensure_windows_local_drive(path: Path) -> None:
    if os.name != "nt":
        return
    if _windows_drive_type(path.anchor) not in {2, 3, 6}:
        raise ChatHistoryError("Chat history requires a local Windows drive.")


def _windows_local_app_data() -> Path:
    import ctypes

    class Guid(ctypes.Structure):
        _fields_ = [
            ("data1", ctypes.c_uint32),
            ("data2", ctypes.c_uint16),
            ("data3", ctypes.c_uint16),
            ("data4", ctypes.c_ubyte * 8),
        ]

    folder_id = Guid(
        0xF1B32785,
        0x6FBA,
        0x4FCF,
        (ctypes.c_ubyte * 8)(0x9D, 0x55, 0x7B, 0x8E, 0x7F, 0x15, 0x70, 0x91),
    )
    try:
        shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(Guid),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        folder_path = ctypes.c_void_p()
        result = shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(folder_path)
        )
        if result != 0 or not folder_path.value:
            raise OSError("Known-folder lookup failed.")
        try:
            base = Path(ctypes.wstring_at(folder_path.value))
        finally:
            ctypes.WinDLL("ole32").CoTaskMemFree(folder_path)
    except (AttributeError, OSError) as exc:
        raise ChatHistoryError(
            "Could not resolve the current user's local chat-history location."
        ) from exc
    if not base.is_absolute() or base.drive.startswith("\\\\"):
        raise ChatHistoryError("Chat history requires a local Windows user-data folder.")
    _ensure_windows_local_drive(base)
    return base


def _ensure_no_windows_reparse_points(path: Path) -> None:
    if os.name != "nt":
        return
    for candidate in reversed((path, *path.parents)):
        try:
            info = candidate.lstat()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise ChatHistoryError("Could not validate the local chat-history location.") from exc
        if getattr(info, "st_file_attributes", 0) & 0x400:
            raise ChatHistoryError(
                "The local chat-history location must not contain a symbolic link or junction."
            )


def default_history_path() -> Path:
    configured_path = os.environ.get("RAG_CHAT_HISTORY_PATH", "").strip()
    if os.name == "nt":
        expected = _windows_local_app_data() / "LocalAIRepositoryAssistant" / "chat-history.sqlite3"
        if configured_path:
            candidate = Path(configured_path).expanduser()
            if not candidate.is_absolute():
                raise ChatHistoryError("RAG_CHAT_HISTORY_PATH must be an absolute path.")
            try:
                same_path = os.path.abspath(candidate) == os.path.abspath(expected)
            except OSError as exc:
                raise ChatHistoryError(
                    "Could not resolve the current user's local chat-history location."
                ) from exc
            if not same_path:
                raise ChatHistoryError(
                    "On Windows, chat history must use the current user's LocalAppData folder."
                )
        return expected
    if configured_path:
        candidate = Path(configured_path).expanduser()
        if not candidate.is_absolute():
            raise ChatHistoryError("RAG_CHAT_HISTORY_PATH must be an absolute path.")
        return candidate
    if os.name == "darwin":
        return (
            Path.home()
            / "Library"
            / "Application Support"
            / ("LocalAIRepositoryAssistant/chat-history.sqlite3")
        )
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "local-ai-repository-assistant" / "chat-history.sqlite3"


def _database_path(path: str | os.PathLike[str] | None) -> Path:
    if path is None:
        return default_history_path()
    candidate = Path(path).expanduser()
    if os.name == "nt":
        expected = default_history_path()
        try:
            same_path = os.path.abspath(candidate) == os.path.abspath(expected)
        except OSError as exc:
            raise ChatHistoryError(
                "Could not resolve the current user's local chat-history location."
            ) from exc
        if not same_path:
            raise ChatHistoryError(
                "On Windows, chat history must use the current user's LocalAppData folder."
            )
        return expected
    return candidate


def _secure_parent(path: Path, *, create: bool) -> None:
    _ensure_no_windows_reparse_points(path.parent)
    existed = path.parent.exists()
    if not create and not existed:
        return
    if path.parent.is_symlink():
        raise ChatHistoryError("The local chat-history directory must not be a symbolic link.")
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        info = path.parent.stat()
        if info.st_uid != os.geteuid():
            raise ChatHistoryError("The local chat-history directory must belong to the app user.")
        if stat.S_IMODE(info.st_mode) & 0o077:
            if existed:
                raise ChatHistoryError(
                    "The local chat-history directory must be private to the app user."
                )
            os.chmod(path.parent, 0o700)


def _connect(path: Path, *, create: bool = True) -> sqlite3.Connection | None:
    if not create and not path.exists():
        return None
    for item in (
        path,
        *(Path(f"{path}{suffix}") for suffix in ("-journal", "-wal", "-shm")),
    ):
        _ensure_no_windows_reparse_points(item)
    if path.is_symlink():
        raise ChatHistoryError("The local chat-history file must not be a symbolic link.")
    _secure_parent(path, create=create)
    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(path, flags, 0o600)
    os.close(descriptor)
    if os.name != "nt":
        if path.stat().st_uid != os.geteuid():
            raise ChatHistoryError("The local chat-history file must belong to the app user.")
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    connection = sqlite3.connect(path, timeout=5)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA secure_delete = ON")
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                turns TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        columns = connection.execute("PRAGMA table_info(conversations)").fetchall()
        if not any(column["name"] == "revision" for column in columns):
            connection.execute(
                "ALTER TABLE conversations ADD COLUMN revision INTEGER NOT NULL DEFAULT 0"
            )
        connection.commit()
    except sqlite3.Error:
        connection.rollback()
        connection.close()
        raise
    return connection


@contextmanager
def _database(path: Path, *, create: bool = True) -> Iterator[sqlite3.Connection | None]:
    try:
        connection = _connect(path, create=create)
    except (OSError, sqlite3.Error) as exc:
        raise ChatHistoryError(
            "Could not access local chat history. Check storage permissions and "
            "available disk space."
        ) from exc
    if connection is None:
        yield None
        return
    try:
        yield connection
        connection.commit()
    except (OSError, sqlite3.Error) as exc:
        connection.rollback()
        raise ChatHistoryError(
            "Could not access local chat history. Check storage permissions and "
            "available disk space."
        ) from exc
    finally:
        connection.close()


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _json_value(item) for key, item in value.items()}
    raise ValueError("The transcript contains a value that cannot be saved safely.")


def _encode_source(source: SimpleNamespace) -> dict[str, Any]:
    chunk = source.chunk
    return {
        "repository": source.repository,
        "identity": source.identity,
        "chunk": {
            "path": chunk.path,
            "start_line": chunk.start_line,
            "end_line": chunk.end_line,
            "text": chunk.text,
        },
    }


def _encode_turn(turn: dict[str, Any]) -> dict[str, Any]:
    encoded = _json_value({key: value for key, value in turn.items() if key != "display"})
    display = turn.get("display", {})
    encoded_display = {
        key: _json_value(value) for key, value in display.items() if key != "last_answer"
    }
    if "last_answer" in display:
        scope, method, model, question, answer, sources = display["last_answer"]
        encoded_display["last_answer"] = [
            scope,
            method,
            model,
            question,
            answer,
            [_encode_source(source) for source in sources],
        ]
    encoded["display"] = encoded_display
    return encoded


def _tuple_value(value: Any) -> Any:
    return tuple(_tuple_value(item) for item in value) if isinstance(value, list) else value


def _decode_source(source: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        repository=source["repository"],
        identity=source["identity"],
        chunk=SimpleNamespace(**source["chunk"]),
    )


def _decode_turn(turn: dict[str, Any]) -> dict[str, Any]:
    decoded = dict(turn)
    decoded["scope_key"] = _tuple_value(decoded.get("scope_key"))
    decoded["generations"] = [tuple(generation) for generation in decoded.get("generations", [])]
    display = dict(decoded.get("display", {}))
    for key in ("last_answer_scope_key", "last_question_timing_scope_key"):
        if key in display:
            display[key] = _tuple_value(display[key])
    if "last_answer_generations" in display:
        display["last_answer_generations"] = [
            tuple(generation) for generation in display["last_answer_generations"]
        ]
    if "last_question_timing_request" in display:
        display["last_question_timing_request"] = _tuple_value(
            display["last_question_timing_request"]
        )
    if "last_answer" in display:
        scope, method, model, question, answer, sources = display["last_answer"]
        display["last_answer"] = (
            scope,
            method,
            model,
            question,
            answer,
            [_decode_source(source) for source in sources],
        )
    decoded["display"] = display
    return decoded


def _serialized_turns(turns: list[dict[str, Any]]) -> str:
    if not isinstance(turns, list) or not turns or len(turns) > MAX_CHAT_TURNS:
        raise ValueError(f"A saved conversation must contain 1 to {MAX_CHAT_TURNS} turns.")
    serialized = json.dumps(
        [_encode_turn(turn) for turn in turns],
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
    if len(serialized.encode("utf-8")) > MAX_SAVED_CHAT_BYTES:
        raise ChatHistoryError(
            f"This conversation exceeds the {MAX_SAVED_CHAT_BYTES // (1024 * 1024)} MiB "
            "local history limit and was not saved."
        )
    return serialized


def _conversation_title(title: str) -> str:
    if not isinstance(title, str):
        raise ValueError("A saved conversation title must be text.")
    return title.strip()[:MAX_TITLE_CHARS] or "Untitled chat"


def _valid_scope_key(value: Any) -> bool:
    if value is None:
        return True
    if not isinstance(value, list):
        return False
    if len(value) == 1:
        return isinstance(value[0], str) and value[0] in {"none", "all"}
    if len(value) != 2:
        return False
    kind, repositories = value
    if kind == "legacy":
        return isinstance(repositories, str)
    return (
        isinstance(kind, str)
        and kind in {"all", "repositories"}
        and isinstance(repositories, list)
        and all(isinstance(repository_id, str) for repository_id in repositories)
    )


def _valid_timings(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    for key, timing in value.items():
        if not isinstance(key, str) or type(timing) not in {int, float} or timing < 0:
            return False
        try:
            if not math.isfinite(timing):
                return False
        except OverflowError:
            return False
    return True


def _valid_iterative_details(details: Any, source_count: int | None) -> bool:
    required = {
        "model_calls",
        "rounds",
        "stage",
        "objective",
        "required",
        "distinctions",
        "gaps",
    }
    if not isinstance(details, dict) or not required.issubset(details):
        return False
    if (
        type(details["model_calls"]) is not int
        or details["model_calls"] < 0
        or not isinstance(details["stage"], str)
        or (details["objective"] is not None and not isinstance(details["objective"], str))
        or not isinstance(details["rounds"], list)
        or not isinstance(details["required"], list)
        or any(not isinstance(item, str) for item in details["required"])
        or not isinstance(details["distinctions"], list)
        or any(not isinstance(item, str) for item in details["distinctions"])
        or (
            details["gaps"] is not None
            and (
                not isinstance(details["gaps"], list)
                or any(not isinstance(item, str) for item in details["gaps"])
            )
        )
        or (
            "candidate_attempts" in details
            and (
                type(details["candidate_attempts"]) is not int or details["candidate_attempts"] < 0
            )
        )
    ):
        return False
    for round_item in details["rounds"]:
        if (
            not isinstance(round_item, list)
            or len(round_item) != 2
            or type(round_item[0]) is not int
            or round_item[0] < 1
            or not isinstance(round_item[1], list)
            or any(not isinstance(term, str) for term in round_item[1])
        ):
            return False
    assessments = details.get("candidate_assessments", [])
    if not isinstance(assessments, list):
        return False
    for assessment in assessments:
        if (
            not isinstance(assessment, dict)
            or type(assessment.get("source")) is not int
            or assessment["source"] < 1
            or (source_count is not None and assessment["source"] > source_count)
            or not isinstance(assessment.get("supports"), bool)
            or not isinstance(assessment.get("reason"), str)
            or not isinstance(assessment.get("quotes", []), list)
            or any(not isinstance(quote, str) for quote in assessment.get("quotes", []))
        ):
            return False
    return True


def _valid_source_numbers(value: Any, source_count: int) -> bool:
    return isinstance(value, list) and all(
        type(number) is int and 1 <= number <= source_count for number in value
    )


def _valid_agent_details(details: Any) -> bool:
    if not isinstance(details, dict):
        return False
    if "activity" not in details:
        return True
    activity = details["activity"]
    return isinstance(activity, list) and all(
        isinstance(item, dict)
        and isinstance(item.get("action"), str)
        and isinstance(item.get("status"), str)
        for item in activity
    )


def _valid_turn(turn: Any) -> bool:
    required_fields = {
        "id",
        "question",
        "method",
        "model",
        "scope",
        "scope_key",
        "generations",
        "outcome",
        "error",
        "discarded",
        "details",
        "timings",
        "display",
    }
    if not isinstance(turn, dict) or not required_fields.issubset(turn):
        return False
    if (
        type(turn["id"]) is not int
        or turn["id"] < 1
        or any(not isinstance(turn[key], str) for key in ("question", "method", "model", "scope"))
        or not isinstance(turn["outcome"], str)
        or turn["outcome"] not in {"answered", "failed", "cancelled"}
        or not isinstance(turn["generations"], list)
        or any(
            not isinstance(generation, list)
            or len(generation) != 2
            or any(not isinstance(value, str) for value in generation)
            for generation in turn["generations"]
        )
        or not _valid_scope_key(turn["scope_key"])
        or not isinstance(turn["details"], dict)
        or not _valid_timings(turn["timings"])
        or not isinstance(turn["display"], dict)
        or not isinstance(turn["discarded"], bool)
        or (turn["error"] is not None and not isinstance(turn["error"], str))
    ):
        return False
    display = turn["display"]
    if turn["method"] == "Agent" and (
        not _valid_agent_details(turn["details"])
        or (
            "last_agent_output_details" in display
            and not _valid_agent_details(display["last_agent_output_details"])
        )
    ):
        return False
    for key in ("last_answer_scope_key", "last_question_timing_scope_key"):
        if key in display and not _valid_scope_key(display[key]):
            return False
    if "last_question_timing_request" in display and (
        not isinstance(display["last_question_timing_request"], list)
        or len(display["last_question_timing_request"]) != 4
        or any(not isinstance(value, str) for value in display["last_question_timing_request"])
    ):
        return False
    if "last_answer_generations" in display:
        generations = display["last_answer_generations"]
        if not isinstance(generations, list) or any(
            not isinstance(generation, list)
            or len(generation) != 2
            or any(not isinstance(value, str) for value in generation)
            for generation in generations
        ):
            return False
    answer = display.get("last_answer")
    if turn["outcome"] != "answered" and "last_answer" not in display:
        if (
            turn["method"] == "Iterative"
            and turn["details"]
            and not _valid_iterative_details(turn["details"], None)
        ):
            return False
        if (
            turn["method"] == "Iterative"
            and "last_iterative_details" in display
            and not _valid_iterative_details(display["last_iterative_details"], None)
        ):
            return False
        return True
    if (
        not isinstance(answer, list)
        or len(answer) != 6
        or any(not isinstance(value, str) for value in answer[:5])
        or not isinstance(answer[5], list)
    ):
        return False
    for source in answer[5]:
        if not isinstance(source, dict) or not {
            "repository",
            "identity",
            "chunk",
        }.issubset(source):
            return False
        chunk = source["chunk"]
        if (
            not isinstance(source["repository"], str)
            or (source["identity"] is not None and not isinstance(source["identity"], str))
            or not isinstance(chunk, dict)
            or not {"path", "start_line", "end_line", "text"}.issubset(chunk)
            or not isinstance(chunk["path"], str)
            or type(chunk["start_line"]) is not int
            or type(chunk["end_line"]) is not int
            or chunk["start_line"] < 1
            or chunk["end_line"] < chunk["start_line"]
            or not isinstance(chunk["text"], str)
        ):
            return False
    if turn["method"] == "Iterative":
        if (
            not _valid_iterative_details(display.get("last_iterative_details"), len(answer[5]))
            or not _valid_source_numbers(display.get("last_iterative_evidence"), len(answer[5]))
            or not _valid_source_numbers(
                display.get("last_iterative_incomplete_lines"), len(answer[5])
            )
        ):
            return False
    return True


def _valid_turn_count(payload: str) -> tuple[int | None, bool]:
    if len(payload) > MAX_SAVED_CHAT_BYTES:
        return None, True
    try:
        turns = json.loads(payload)
    except (json.JSONDecodeError, RecursionError, ValueError):
        return None, True
    if (
        not isinstance(turns, list)
        or not turns
        or len(turns) > MAX_CHAT_TURNS
        or any(not _valid_turn(turn) for turn in turns)
    ):
        return None, True
    return len(turns), False


def list_conversations(
    path: str | os.PathLike[str] | None = None,
) -> list[dict[str, Any]]:
    database_path = _database_path(path)
    with _database(database_path, create=False) as connection:
        if connection is None:
            return []
        try:
            rows = connection.execute(
                """
                SELECT id, title, created_at, updated_at, revision, turns
                FROM conversations ORDER BY updated_at DESC, id
                """
            ).fetchall()
            conversations = []
            for row in rows:
                turn_count, corrupt = _valid_turn_count(row["turns"])
                conversations.append(
                    {
                        "id": row["id"],
                        "title": row["title"],
                        "created_at": row["created_at"],
                        "updated_at": row["updated_at"],
                        "revision": row["revision"],
                        "turn_count": turn_count,
                        "corrupt": corrupt,
                    }
                )
            return conversations
        except sqlite3.Error as exc:
            raise ChatHistoryError(
                "Could not read local chat history. It may be damaged; use the recovery control "
                "to remove it."
            ) from exc


def save_conversation(
    conversation_id: str,
    title: str,
    turns: list[dict[str, Any]],
    path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(conversation_id, str) or not conversation_id or len(conversation_id) > 128:
        raise ValueError("Invalid saved conversation identifier.")
    title = _conversation_title(title)
    serialized = _serialized_turns(turns)
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    database_path = _database_path(path)
    with _database(database_path) as connection:
        try:
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            if exists is not None:
                raise ChatHistoryConflictError(
                    "This saved conversation already exists; it was not overwritten."
                )
            count = connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            if count >= MAX_SAVED_CONVERSATIONS:
                raise ChatHistoryLimitError(
                    f"Local history is limited to {MAX_SAVED_CONVERSATIONS} conversations. "
                    "Delete a saved conversation before saving another."
                )
            connection.execute(
                """
                INSERT INTO conversations (id, title, created_at, updated_at, turns, revision)
                VALUES (?, ?, ?, ?, ?, 0)
                """,
                (conversation_id, title, now, now, serialized),
            )
            row = connection.execute(
                "SELECT created_at, revision FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            connection.commit()
            return {
                "id": conversation_id,
                "title": title,
                "created_at": row["created_at"],
                "updated_at": now,
                "revision": row["revision"],
                "turn_count": len(turns),
            }
        except ChatHistoryConflictError:
            connection.rollback()
            raise
        except ChatHistoryLimitError:
            connection.rollback()
            raise
        except sqlite3.Error as exc:
            connection.rollback()
            raise ChatHistoryError(
                "Could not save this conversation locally. Check storage permissions and "
                "available disk space."
            ) from exc


def update_conversation(
    conversation_id: str,
    title: str,
    turns: list[dict[str, Any]],
    *,
    expected_revision: int,
    path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    if not isinstance(conversation_id, str) or not conversation_id or len(conversation_id) > 128:
        raise ValueError("Invalid saved conversation identifier.")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("The saved conversation version is required.")
    title = _conversation_title(title)
    serialized = _serialized_turns(turns)
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    with _database(_database_path(path), create=False) as connection:
        if connection is None:
            raise ChatHistoryNotFoundError("This saved conversation no longer exists.")
        try:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE conversations
                SET title = ?, updated_at = ?, turns = ?, revision = revision + 1
                WHERE id = ? AND revision = ?
                """,
                (title, now, serialized, conversation_id, expected_revision),
            )
            if cursor.rowcount == 0:
                exists = connection.execute(
                    "SELECT 1 FROM conversations WHERE id = ?", (conversation_id,)
                ).fetchone()
                if exists is None:
                    raise ChatHistoryNotFoundError(
                        "This saved conversation was deleted in another session."
                    )
                raise ChatHistoryConflictError(
                    "This saved conversation changed in another session."
                )
            row = connection.execute(
                "SELECT created_at, revision FROM conversations WHERE id = ?", (conversation_id,)
            ).fetchone()
            connection.commit()
            return {
                "id": conversation_id,
                "title": title,
                "created_at": row["created_at"],
                "updated_at": now,
                "revision": row["revision"],
                "turn_count": len(turns),
            }
        except ChatHistoryNotFoundError:
            connection.rollback()
            raise
        except ChatHistoryConflictError:
            connection.rollback()
            raise
        except sqlite3.Error as exc:
            connection.rollback()
            raise ChatHistoryError(
                "Could not update this saved conversation. Check storage permissions and "
                "available disk space."
            ) from exc


def load_conversation(
    conversation_id: str, path: str | os.PathLike[str] | None = None
) -> dict | None:
    with _database(_database_path(path), create=False) as connection:
        if connection is None:
            return None
        try:
            row = connection.execute(
                """
                SELECT id, title, created_at, updated_at, revision, turns
                FROM conversations WHERE id = ?
                """,
                (conversation_id,),
            ).fetchone()
            if row is None:
                return None
            payload = row["turns"]
            if len(payload) > MAX_SAVED_CHAT_BYTES:
                raise ValueError("Saved conversation exceeds the local size limit.")
            turns = json.loads(payload)
            if (
                not isinstance(turns, list)
                or not turns
                or len(turns) > MAX_CHAT_TURNS
                or any(not _valid_turn(turn) for turn in turns)
            ):
                raise ValueError("Invalid saved turn list.")
            return {
                "id": row["id"],
                "title": row["title"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "revision": row["revision"],
                "turns": [_decode_turn(turn) for turn in turns],
            }
        except (
            sqlite3.Error,
            json.JSONDecodeError,
            IndexError,
            KeyError,
            OverflowError,
            RecursionError,
            TypeError,
            ValueError,
        ) as exc:
            raise ChatHistoryError(
                "Could not restore this saved conversation. It may be damaged; delete it or "
                "clear local history."
            ) from exc


def delete_conversation(conversation_id: str, path: str | os.PathLike[str] | None = None) -> bool:
    with _database(_database_path(path), create=False) as connection:
        if connection is None:
            return False
        try:
            cursor = connection.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )
            return cursor.rowcount > 0
        except sqlite3.Error as exc:
            raise ChatHistoryError(
                "Could not delete the saved conversation. Check local storage permissions."
            ) from exc


def clear_history(path: str | os.PathLike[str] | None = None) -> int:
    with _database(_database_path(path), create=False) as connection:
        if connection is None:
            return 0
        try:
            count = connection.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            connection.execute("DELETE FROM conversations")
            return count
        except sqlite3.Error as exc:
            raise ChatHistoryError(
                "Could not clear saved conversation history. Check local storage permissions."
            ) from exc


def remove_history_store(path: str | os.PathLike[str] | None = None) -> bool:
    try:
        database_path = _database_path(path)
        _ensure_no_windows_reparse_points(database_path)
        if not database_path.exists():
            return False
        _secure_parent(database_path, create=False)
        paths = [
            database_path,
            *(Path(f"{database_path}{suffix}") for suffix in ("-journal", "-wal", "-shm")),
        ]
        for item in paths:
            _ensure_no_windows_reparse_points(item)
            if item.is_symlink():
                raise ChatHistoryError("The local chat-history store contains a symbolic link.")
        removed = False
        for item in paths:
            if item.exists():
                item.unlink()
                removed = True
        return removed
    except ChatHistoryError:
        raise
    except OSError as exc:
        raise ChatHistoryError(
            "Could not remove the unreadable local chat-history file. Check storage permissions."
        ) from exc
