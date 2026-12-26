"""Streamlit interface for the local repository assistant."""

import os
import unicodedata
from copy import deepcopy
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from uuid import uuid4

import httpx
import streamlit as st
from markdown_it import MarkdownIt

from rag_ui import chat_history as local_chat_history
from rag_ui.api_client import APIClientError, RAGAPIClient
from rag_ui.mermaid import (
    MAX_CHAT_PREVIEW_BYTES,
    MAX_DIAGRAM_PREVIEWS,
    DiagramPreview,
    PreviewBudget,
    extract_mermaid_blocks,
    render_mermaid_previews,
)

MAX_QUESTION_CHARS = 2_000
MAX_CHAT_TURNS = 20
NO_CITATION_WARNING = "The model did not cite a source; verify this answer manually."
NO_REPOSITORY_SELECTION = "No repository"
NO_REPOSITORY_SCOPE = ("none",)
AGENT_NO_REPOSITORY_LABEL = "Agent scope: No repository"
UNKNOWN_REPOSITORY_SCOPE = "Unknown repository scope"
REPOSITORY_EXAMPLE_PROMPTS = (
    "Where is configuration loaded?",
    "Explain how requests are handled.",
    "How do I run the tests?",
    "Show me the code that starts the application.",
    "What UI frameworks are used in this repository?",
)
GENERAL_EXAMPLE_PROMPTS = (
    "Show me HTML code for Hello World.",
    "Create a Mermaid diagram for an HTML Hello World page.",
    "Explain what an API is.",
    "Write a Python function that reverses a string.",
)


def normalize_model_name(model: str) -> str:
    return model.removesuffix(":latest")


def escape_display_text(value: str) -> str:
    escaped = []
    for character in value:
        category = unicodedata.category(character)
        codepoint = ord(character)
        if (
            category in {"Cc", "Cf", "Cs", "Zl", "Zp"}
            or not character.isprintable()
            or codepoint == 0x034F
            or 0x115F <= codepoint <= 0x1160
            or 0x17B4 <= codepoint <= 0x17B5
            or 0x180B <= codepoint <= 0x180F
            or 0x3164 == codepoint
            or 0xFE00 <= codepoint <= 0xFE0F
            or 0xFFA0 == codepoint
            or 0x1BCA0 <= codepoint <= 0x1BCA3
            or 0x1D173 <= codepoint <= 0x1D17A
            or 0xE0000 <= codepoint <= 0xE0FFF
        ):
            escaped.append(f"\\u{codepoint:04x}" if codepoint <= 0xFFFF else f"\\U{codepoint:08x}")
        else:
            escaped.append(character)
    return "".join(escaped)


def escape_markdown_text(value: str) -> str:
    markdown_special = frozenset(r"\`*_{}[]()!<>|~")
    display_text = escape_display_text(value)
    escaped = []
    for character in display_text:
        if character == "&":
            escaped.append("&amp;")
        elif character in markdown_special:
            escaped.append(f"\\{character}")
        else:
            escaped.append(character)
    return "".join(escaped)


def _history_notice(message: str, *, error: bool = False) -> None:
    st.session_state["chat_history_notice"] = {"message": message, "error": error}


def _has_legacy_answer() -> bool:
    return not st.session_state.get("chat_history") and "last_answer" in st.session_state


def _has_unsaved_chat() -> bool:
    if _has_legacy_answer():
        return True
    history = st.session_state.get("chat_history")
    has_transcript = bool(history)
    return has_transcript and (
        not st.session_state.get("saved_chat_id")
        or bool(st.session_state.get("chat_history_save_failed"))
        or bool(st.session_state.get("saved_chat_update_failed"))
    )


def _legacy_answer_turn() -> dict | None:
    if not _has_legacy_answer():
        return None
    captured = {
        key: st.session_state[key] for key in ANSWER_DISPLAY_KEYS if key in st.session_state
    }
    answer = captured["last_answer"]
    if (
        not isinstance(answer, (list, tuple))
        or len(answer) != 6
        or any(not isinstance(value, str) for value in answer[:5])
        or not isinstance(answer[5], list)
    ):
        return None
    sequence = st.session_state.get("chat_sequence", 0)
    if type(sequence) is not int or sequence < 1:
        sequence = 1
    return {
        "id": sequence,
        "question": answer[3],
        "method": answer[1],
        "model": answer[2],
        "scope": answer[0],
        "scope_key": captured.get("last_answer_scope_key"),
        "generations": captured.get("last_answer_generations", []),
        "outcome": "answered",
        "error": None,
        "discarded": False,
        "details": captured.get(
            "last_agent_output_details", captured.get("last_iterative_details", {})
        ),
        "timings": captured.get("last_question_timings", {}),
        "display": captured,
    }


def _active_chat_title(turns: list[dict]) -> str:
    title = " ".join(str(turns[0]["question"]).split())[: local_chat_history.MAX_TITLE_CHARS]
    return title or "Untitled chat"


def save_active_chat() -> None:
    has_legacy_answer = _has_legacy_answer()
    legacy_turn = _legacy_answer_turn() if has_legacy_answer else None
    if st.session_state.get("saved_chat_id") and not has_legacy_answer:
        persist_saved_chat()
        return
    turns = st.session_state.get("chat_history", [])
    if has_legacy_answer:
        if legacy_turn is None:
            _history_notice(
                "This session-only answer is incomplete and could not be saved.", error=True
            )
            return
        turns = [legacy_turn]
        st.session_state["chat_history"] = turns
        st.session_state["chat_sequence"] = legacy_turn["id"]
        for key in ("saved_chat_id", "saved_chat_title", "saved_chat_revision"):
            st.session_state.pop(key, None)
    if not turns:
        return
    conversation_id = uuid4().hex
    title = _active_chat_title(turns)
    try:
        summary = local_chat_history.save_conversation(conversation_id, title, turns)
    except (local_chat_history.ChatHistoryError, OSError, ValueError) as exc:
        st.session_state["chat_history_save_failed"] = True
        _history_notice(f"Could not save this chat locally: {exc}", error=True)
        return
    st.session_state["saved_chat_id"] = conversation_id
    st.session_state["saved_chat_title"] = summary["title"]
    st.session_state["saved_chat_revision"] = summary["revision"]
    st.session_state["saved_chat_selection"] = conversation_id
    st.session_state.pop("chat_history_save_failed", None)
    st.session_state.pop("saved_chat_update_failed", None)
    st.session_state.pop("confirm_discard_unsaved_chat", None)
    _history_notice("Chat saved locally. Earlier turns are not sent to the model.")


def persist_saved_chat() -> None:
    conversation_id = st.session_state.get("saved_chat_id")
    turns = st.session_state.get("chat_history", [])
    if not conversation_id or not turns:
        return
    title = st.session_state.get("saved_chat_title") or _active_chat_title(turns)
    try:
        summary = local_chat_history.update_conversation(
            conversation_id,
            title,
            turns,
            expected_revision=st.session_state.get("saved_chat_revision", -1),
        )
    except local_chat_history.ChatHistoryNotFoundError:
        st.session_state.pop("saved_chat_id", None)
        st.session_state.pop("saved_chat_title", None)
        st.session_state.pop("saved_chat_revision", None)
        st.session_state.pop("saved_chat_update_failed", None)
        st.session_state["chat_history_save_failed"] = True
        _history_notice(
            "This chat was deleted in another session. Its current transcript remains in memory "
            "but is no longer saved; use Save chat to create a new saved copy.",
            error=True,
        )
    except local_chat_history.ChatHistoryConflictError:
        st.session_state.pop("saved_chat_id", None)
        st.session_state.pop("saved_chat_title", None)
        st.session_state.pop("saved_chat_revision", None)
        st.session_state.pop("saved_chat_update_failed", None)
        st.session_state["chat_history_save_failed"] = True
        _history_notice(
            "This saved chat changed in another session. Your current transcript remains in "
            "memory; use Save chat to keep it as a separate copy.",
            error=True,
        )
    except (local_chat_history.ChatHistoryError, OSError, ValueError) as exc:
        st.session_state["chat_history_save_failed"] = True
        st.session_state["saved_chat_update_failed"] = True
        _history_notice(f"Could not update this saved chat locally: {exc}", error=True)
    else:
        st.session_state["saved_chat_revision"] = summary["revision"]
        st.session_state.pop("chat_history_save_failed", None)
        st.session_state.pop("saved_chat_update_failed", None)
        st.session_state.pop("confirm_discard_unsaved_chat", None)
        st.session_state.pop("chat_history_notice", None)


def open_saved_chat() -> None:
    conversation_id = st.session_state.get("saved_chat_selection")
    if not conversation_id:
        return
    if _has_unsaved_chat() and not st.session_state.get("confirm_discard_unsaved_chat", False):
        _history_notice(
            "Save this chat or confirm discarding it before opening another saved chat.",
            error=True,
        )
        return
    try:
        conversation = local_chat_history.load_conversation(conversation_id)
    except (local_chat_history.ChatHistoryError, OSError, ValueError) as exc:
        _history_notice(f"Could not restore this saved chat: {exc}", error=True)
        return
    if conversation is None:
        _history_notice("This saved chat is no longer available.", error=True)
        return
    for key in (
        *ANSWER_DISPLAY_KEYS,
        "last_search_failure",
        "last_search_failure_scope",
        "last_search_failure_scope_key",
        "latest_answer_attempt",
    ):
        st.session_state.pop(key, None)
    st.session_state["chat_history"] = conversation["turns"]
    st.session_state["chat_sequence"] = max(turn["id"] for turn in conversation["turns"])
    st.session_state["saved_chat_id"] = conversation_id
    st.session_state["saved_chat_title"] = conversation["title"]
    st.session_state["saved_chat_revision"] = conversation["revision"]
    st.session_state["question_input"] = ""
    st.session_state.pop("agent_mermaid_cache", None)
    st.session_state.pop("mermaid_preview_cache", None)
    st.session_state.pop("chat_history_save_failed", None)
    st.session_state.pop("saved_chat_update_failed", None)
    st.session_state.pop("confirm_discard_unsaved_chat", None)
    _history_notice(
        "Opened saved chat. Earlier turns are displayed only and were not sent to the model."
    )


def delete_saved_chat() -> None:
    conversation_id = st.session_state.get("saved_chat_selection")
    if not conversation_id:
        return
    try:
        deleted = local_chat_history.delete_conversation(conversation_id)
    except (local_chat_history.ChatHistoryError, OSError, ValueError) as exc:
        _history_notice(f"Could not delete this saved chat: {exc}", error=True)
        return
    if not deleted:
        _history_notice("This saved chat is no longer available.", error=True)
    else:
        _history_notice("Saved chat deleted. The current in-memory transcript is unchanged.")
    if deleted and st.session_state.get("saved_chat_id") == conversation_id:
        st.session_state.pop("saved_chat_id", None)
        st.session_state.pop("saved_chat_title", None)
        st.session_state.pop("saved_chat_revision", None)
        st.session_state.pop("chat_history_save_failed", None)
        st.session_state.pop("saved_chat_update_failed", None)
        st.session_state.pop("confirm_discard_unsaved_chat", None)
    try:
        conversations = local_chat_history.list_conversations()
    except (local_chat_history.ChatHistoryError, OSError, ValueError) as exc:
        _history_notice(
            f"The saved chat was deleted, but the history list could not be refreshed. {exc}",
            error=True,
        )
        return
    if conversations:
        st.session_state["saved_chat_selection"] = conversations[0]["id"]
    else:
        st.session_state.pop("saved_chat_selection", None)


def clear_saved_chats() -> None:
    try:
        removed = local_chat_history.clear_history()
    except (local_chat_history.ChatHistoryError, OSError, ValueError) as exc:
        _history_notice(f"Could not clear saved chat history: {exc}", error=True)
        return
    st.session_state.pop("saved_chat_id", None)
    st.session_state.pop("saved_chat_title", None)
    st.session_state.pop("saved_chat_revision", None)
    st.session_state.pop("saved_chat_selection", None)
    st.session_state.pop("chat_history_save_failed", None)
    st.session_state.pop("saved_chat_update_failed", None)
    st.session_state.pop("confirm_discard_unsaved_chat", None)
    st.session_state["confirm_clear_saved_chats"] = False
    _history_notice(
        f"Deleted {removed} saved conversation(s). The current transcript is unchanged."
    )


def remove_unreadable_history() -> None:
    try:
        removed = local_chat_history.remove_history_store()
    except (local_chat_history.ChatHistoryError, OSError, ValueError) as exc:
        _history_notice(f"Could not remove unreadable local chat history: {exc}", error=True)
        return
    st.session_state.pop("saved_chat_id", None)
    st.session_state.pop("saved_chat_title", None)
    st.session_state.pop("saved_chat_revision", None)
    st.session_state.pop("saved_chat_selection", None)
    st.session_state.pop("confirm_remove_unreadable_history", None)
    _history_notice(
        "Removed the unreadable local history file. The current in-memory transcript is unchanged."
        if removed
        else "No local history file remained to remove."
    )


def agent_repository_display(identity: str, label: str) -> str:
    return f"Repository · {escape_display_text(label)} · [id: {escape_display_text(identity)}]"


def agent_repository_markdown_display(identity: str, label: str) -> str:
    return f"Repository · {escape_markdown_text(label)} · [id: {escape_markdown_text(identity)}]"


def repository_markdown_display(identity: str, label: str, *, general: bool) -> str:
    if general:
        return agent_repository_markdown_display(identity, label)
    return escape_markdown_text(label)


def agent_scope_display(label: str, scope_key: tuple | None) -> str:
    if scope_key == NO_REPOSITORY_SCOPE:
        return AGENT_NO_REPOSITORY_LABEL
    if isinstance(scope_key, tuple) and len(scope_key) == 2 and scope_key[0] == "all":
        return "All repositories"
    if (
        isinstance(scope_key, tuple)
        and len(scope_key) == 2
        and scope_key[0] == "repositories"
        and isinstance(scope_key[1], tuple)
        and len(scope_key[1]) == 1
        and isinstance(scope_key[1][0], str)
    ):
        identity = scope_key[1][0]
        escaped_identity = escape_display_text(identity)
        old_prefix = f"Repository [id: {escaped_identity}] · "
        prefix = "Repository · "
        suffix = f" · [id: {escaped_identity}]"
        if isinstance(label, str):
            if label.startswith(old_prefix):
                label = label[len(old_prefix) :]
            elif label.startswith(prefix) and label.endswith(suffix):
                label = label[len(prefix) : -len(suffix)]
        return agent_repository_display(
            identity,
            label if isinstance(label, str) else "Repository",
        )
    return UNKNOWN_REPOSITORY_SCOPE


def separate_citation_warning(answer: str) -> tuple[str, bool]:
    suffix = "\n\n" + NO_CITATION_WARNING
    if answer.endswith(suffix):
        return answer.removesuffix(suffix), True
    return answer, False


RAG_API_URL = os.environ.get("RAG_API_URL", "").strip()
RAG_API_TOKEN_FILE = os.environ.get("RAG_API_TOKEN_FILE", "").strip()
RAG_API_CLIENT_TOKEN = os.environ.get("RAG_API_CLIENT_TOKEN", "").strip()
if not RAG_API_URL:
    st.error(
        "RAG_API_URL is required. Start the local RAG API and configure "
        "RAG_API_TOKEN_FILE or RAG_API_CLIENT_TOKEN."
    )
    st.stop()
ANSWER_MARKDOWN = MarkdownIt("commonmark", {"html": False, "linkify": False}).disable(
    ["image", "link", "autolink", "reference"]
)

st.set_page_config(page_title="Repository Assistant", page_icon="📚", layout="wide")
if st.session_state.get("answer_job") is not None:
    st.markdown(
        '<style>[data-testid="stStatusWidget"]:has('
        '[data-testid="stStatusWidgetRunningIcon"]) button { display: none !important; }</style>',
        unsafe_allow_html=True,
    )
st.markdown(
    "<style>"
    '[data-testid="stStatusWidgetRunningIcon"] { display: none !important; }'
    '[data-testid="stHeader"], [data-testid="stSidebarHeader"] '
    "{ background: #051e31; border-bottom: 1px solid #0064a5; }"
    '[data-testid="stSidebarContent"] '
    "{ display: flex; flex-direction: column; overflow: hidden; "
    "padding-inline: 0; scrollbar-gutter: auto; }"
    '[data-testid="stSidebarHeader"], [data-testid="stSidebarUserContent"] '
    "{ padding-inline: 1.625rem; }"
    '[data-testid="stSidebarHeader"] { flex: 0 0 auto; }'
    '[data-testid="stSidebarUserContent"] '
    "{ flex: 1 1 auto; min-height: 0; overflow-y: auto; }"
    '[data-testid="stMainBlockContainer"] { max-width: none !important; }'
    ".repository-app-brand { position: fixed; top: 0; left: 20px; height: 60px; "
    "display: flex; align-items: center; gap: 10px; color: #e8f0ff; "
    "font-size: 16px; font-weight: 600; z-index: 999992; pointer-events: none; }"
    ".repository-app-brand-icon { color: #008cff; font-family: monospace; "
    "font-size: 24px; font-weight: 700; }"
    'body:has([data-testid="stExpandSidebarButton"]) .repository-app-brand { left: 56px; }'
    "@media (max-width: 400px) {"
    ".repository-app-brand { gap: 4px; font-size: 12px; }"
    ".repository-app-brand-icon { font-size: 18px; }"
    "}"
    ".st-key-refresh_index button, .st-key-recheck_model button "
    "{ border-color: #69b8ff; color: #69b8ff; }"
    ".st-key-load_model button { min-width: 44px; min-height: 44px; }"
    ".st-key-composer_footer { max-width: 30rem; }"
    ".st-key-new_chat button { width: 44px !important; min-width: 44px !important; "
    "min-height: 44px !important; padding-inline: 0 !important; }"
    '.st-key-composer_footer [data-testid="stHorizontalBlock"], '
    '.st-key-question_box [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; }'
    '.st-key-composer_footer [data-testid="stColumn"] '
    "{ min-width: 0; }"
    '.st-key-question_box [data-testid="stColumn"]:first-child '
    "{ flex: 1 1 0% !important; width: auto !important; min-width: 0; }"
    '.st-key-question_box [data-testid="stColumn"]:last-child '
    "{ flex: 0 0 44px !important; width: 44px !important; min-width: 44px !important; }"
    '.st-key-question_box [data-testid="stButton"] button '
    "{ width: 100%; min-height: 44px; }"
    '.st-key-question_submit [data-testid="stMarkdownContainer"], '
    '.st-key-new_chat [data-testid="stMarkdownContainer"], '
    ".st-key-question_submit kbd "
    "{ position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; "
    "overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }"
    ".st-key-answer_card { background: #10223b; border-color: #1a527a; }"
    ".st-key-answer_card pre { white-space: pre-wrap; overflow-wrap: anywhere; }"
    ".st-key-mobile_history_hint { display: none; }"
    '.st-key-answer_metadata [data-testid="stText"] '
    "{ color: #a3b3cc; font-size: 0.875rem; }"
    ".st-key-answered_question { background: #103354; "
    "border-left: 4px solid #00c8ed; border-radius: 0.35rem; padding: 0.65rem 0.85rem; }"
    "@media (max-width: 767px) {"
    ".st-key-mobile_history_hint { display: block; }"
    '.st-key-composer_footer [data-testid="stColumn"]:first-child '
    "{ flex: 1 1 0% !important; width: auto !important; }"
    '.st-key-composer_footer [data-testid="stColumn"]:last-child '
    "{ flex: 0 0 auto !important; width: auto !important; }"
    '[data-testid="stHorizontalBlock"]:has(.st-key-load_model) { flex-direction: column; }'
    '[data-testid="stHorizontalBlock"]:has(.st-key-load_model) [data-testid="stColumn"] '
    "{ width: 100% !important; flex: 1 1 100% !important; }"
    ".st-key-load_model button { width: 100%; }"
    '.st-key-load_model button [data-testid="stMarkdownContainer"] '
    "{ position: static; width: auto; height: auto; margin: 0; overflow: visible; clip: auto; }"
    "}"
    "@media (max-width: 360px) {"
    '.st-key-composer_footer [data-testid="stHorizontalBlock"] { flex-wrap: wrap; }'
    '.st-key-composer_footer [data-testid="stColumn"]:first-child '
    "{ flex: 1 1 100% !important; }"
    "}"
    "</style>"
    '<div class="repository-app-brand"><span class="repository-app-brand-icon" '
    'aria-hidden="true">&lt;/&gt;</span><span>Repository Assistant</span></div>',
    unsafe_allow_html=True,
)


def rag_api_client():
    client = st.session_state.setdefault("rag_api_client", None)
    if client is None:
        if not RAG_API_URL:
            raise APIClientError(
                "RAG_API_URL is required; Streamlit must not fall back to local RAG."
            )
        client = RAGAPIClient(
            RAG_API_URL,
            token=RAG_API_CLIENT_TOKEN or None,
            token_file=RAG_API_TOKEN_FILE or None,
        )
        st.session_state["rag_api_client"] = client
    return client


def show_iterative_details(details: dict) -> None:
    with st.expander("Search details", expanded=False):
        attempts = details.get("candidate_attempts", 0)
        if attempts:
            st.text(f"Evidence evaluation attempts: {attempts}")
        for assessment in details.get("candidate_assessments", []):
            support = "cited" if assessment["supports"] else "not cited"
            st.text(
                f"Model selection · source [{assessment['source']}] · "
                f"{support}: {assessment['reason']}"
            )
            for quote in assessment.get("quotes", []):
                st.caption("Exact quotation found in the cited excerpt; relevance is unverified.")
                st.code(quote, language=None, wrap_lines=True)
        if details["objective"] is not None:
            st.text("Looking for (model interpretation): " + details["objective"])
            st.text("Search targets (model interpretation): " + "; ".join(details["required"]))
            if details["distinctions"]:
                st.text(
                    "Distinctions (model interpretation): " + "; ".join(details["distinctions"])
                )
        for round_number, terms in details["rounds"]:
            description = (
                "searching terms: " + ", ".join(terms)
                if terms
                else "no usable model terms; checking question anchors"
            )
            st.text(f"Iterative round {round_number}: {description}")
        if details["gaps"] is not None:
            st.text(
                "Outstanding evidence (model interpretation, last assessment): "
                + ("; ".join(details["gaps"]) or "none")
            )


def iterative_status(details: dict) -> str:
    return (
        f"Iterative · Model calls: {details['model_calls']} · "
        f"Literal searches: {len(details['rounds'])} · {details['stage']}"
    )


def show_agent_activity(details: dict, *, state_label: str = "") -> None:
    activity = details.get("activity")
    if not isinstance(activity, list):
        return
    st.subheader("Agent activity")
    stop_reason = details.get("stop_reason")
    if stop_reason:
        st.caption(f"Stop reason: {stop_reason}")
    if "model_calls" in details or "tool_steps" in details:
        prefix = f"{state_label} · " if state_label else ""
        st.caption(
            f"{prefix}Model decisions: {details.get('model_calls', 0)} of 5 · "
            f"Tool steps: {details.get('tool_steps', 0)} of 4"
        )
    for item in activity:
        if not isinstance(item, dict):
            continue
        sequence = item.get("sequence")
        action = item.get("action", "Unknown")
        status = item.get("status", "unknown")
        if action in {"Show code", "Show Mermaid"} and status == "ready to display":
            status = "displayed"
        elif action == "Finish" and status == "complete" and stop_reason == "answered":
            status = "answered"
        label = f"{sequence}. {action} — {status}"
        with st.expander(label, expanded=False):
            st.json(
                {
                    "request": item.get("request"),
                    "result": item.get("result"),
                }
            )


def show_agent_output(
    details: dict,
    api,
    *,
    partial: bool,
    key: str,
    state: str = "running",
    repository_sources_available: bool = False,
    scope_label: str | None = None,
    scope_unknown: bool = False,
    cache: dict | None = None,
    budget: PreviewBudget | None = None,
) -> None:
    activity = details.get("activity")
    status = "Completed"
    if partial:
        status = {
            "running": "Running",
            "cancelled": "Cancelled",
            "failed": "Failed",
        }.get(state, "Incomplete")
        stop_reason = details.get("stop_reason")
        if state == "failed" and stop_reason == "timed_out":
            status = "Timed out"
        elif state == "failed" and stop_reason == "tool_step_limit":
            status = "Tool limit reached"
    show_agent_activity(details, state_label=status)
    st.subheader("Agent output")
    if partial:
        caption = (
            "Partial, unverified output; repository scope could not be confirmed."
            if scope_unknown
            else f"Partial, unverified output for {scope_label}; the agent has not completed."
            if repository_sources_available
            else "Partial, unverified output; the agent has not completed."
        )
    elif scope_unknown:
        caption = "Model-generated, unverified output; repository scope could not be confirmed."
    elif repository_sources_available:
        caption = (
            f"Model-generated, unverified output; repository context: {scope_label}. "
            "Inspect the returned sources."
        )
    else:
        caption = "Model-generated, unverified output; not repository-grounded."
    st.caption(escape_markdown_text(caption))
    if not isinstance(activity, list) or not activity:
        return
    diagrams = [
        DiagramPreview(f"generated diagram {item.get('sequence')} (unverified)", result["content"])
        for item in activity
        if isinstance(item, dict)
        and item.get("action") == "Show Mermaid"
        and isinstance((result := item.get("result")), dict)
        and isinstance(result.get("content"), str)
    ][:MAX_DIAGRAM_PREVIEWS]
    if cache is None:
        cache = st.session_state.setdefault("agent_mermaid_cache", {})
    active_sources = {diagram.code for diagram in diagrams}
    for item in activity:
        if not isinstance(item, dict):
            continue
        result = item.get("result")
        if not isinstance(result, dict) or not isinstance(result.get("content"), str):
            continue
        content = result["content"]
        if item.get("action") == "Show code":
            st.caption(f"Generated code · {result.get('language', 'text')}")
            st.code(content, language=None, wrap_lines=True)
        elif item.get("action") == "Show Mermaid":
            st.caption("Generated Mermaid source")
            st.code(content, language=None, wrap_lines=True)
            preview = next((diagram for diagram in diagrams if diagram.code == content), None)
            if preview is not None:
                render_mermaid_previews(
                    api,
                    [preview],
                    cache=cache,
                    active_sources=active_sources,
                    retry_key=f"{key}_{item.get('sequence')}",
                    repository_sources_available=repository_sources_available,
                    budget=budget,
                )
            else:
                st.caption("Mermaid preview limit reached; source remains visible.")


def timing_summary(timings: dict[str, float]) -> str:
    return " | ".join(
        f"{label}: {timings[label]:.2f}s" if label in timings else f"{label}: not run"
        for label in ("Loading model", "Repository check", "Retrieval", "Model response", "Total")
    )


def record_api_timings(job: dict, api_job: dict) -> None:
    progress = api_job.get("progress")
    result = api_job.get("result")
    timings = result.get("timings") if isinstance(result, dict) else None
    if not isinstance(timings, dict) and isinstance(progress, dict):
        timings = progress.get("timings")
    if not isinstance(timings, dict):
        return
    st.session_state["last_question_timings"] = dict(timings)
    st.session_state["last_question_timing_request"] = (
        job["scope"],
        job["method"],
        job["model"],
        job["question"],
    )
    st.session_state["last_question_timing_scope_key"] = job.get("scope_key")


def record_index_skips(state: dict, api_job: dict) -> None:
    progress = api_job.get("progress")
    skipped = progress.get("skipped") if isinstance(progress, dict) else None
    state.pop("last_scan_skipped", None)
    if isinstance(skipped, list):
        state["last_scan_skipped"] = [item for item in skipped if isinstance(item, str)]


def environment_flag(name: str, default: str) -> bool:
    value = os.environ.get(name, default)
    if value not in ("0", "1"):
        raise ValueError(f"{name} must be 0 or 1.")
    return value == "1"


def stop_unavailable_scope():
    job = st.session_state.get("answer_job")
    if job is None:
        return
    if not job["cancelled"]:
        job["cancelled"] = True
        job["discarded"] = True
        try:
            rag_api_client().cancel_job(job["job_id"])
        except APIClientError:
            pass
    st.session_state["answer_notice"] = (
        "Repository configuration changed; cancellation requested and the answer will be "
        "discarded. Backend termination is unconfirmed."
    )

    @st.fragment(run_every=0.5)
    def wait_for_worker():
        try:
            api_job = rag_api_client().job(job["job_id"])
            if api_job["state"] not in {"running", "cancelling"}:
                st.session_state.pop("answer_job", None)
                st.rerun()
        except APIClientError:
            pass
        st.info(st.session_state["answer_notice"])

    wait_for_worker()


def cancel_pending_index_refresh(repository_id: str) -> None:
    states = st.session_state.get("repository_index_states", {})
    state = states.get(repository_id)
    if not isinstance(state, dict):
        return
    state.pop("pending_index_build_request", None)
    state.pop("waiting_for_index_build", None)
    state["pending_index_build_cancelled"] = True


def request_repository_index_refresh(repository_id: str) -> None:
    st.session_state["requested_repository_index_refresh"] = repository_id


def cancel_active_index_build(repository_id: str) -> None:
    states = st.session_state.get("repository_index_states", {})
    state = states.get(repository_id)
    if not isinstance(state, dict):
        return
    job_id = state.get("api_index_job")
    if not job_id:
        return
    try:
        result = rag_api_client().cancel_job(job_id)
    except APIClientError as exc:
        notices = st.session_state.setdefault("index_build_notices", [])
        notices.append(
            f"{state.get('repository_label', repository_id)}: Could not cancel index build: {exc}"
        )
        return
    state.pop("index_cancel_not_accepted", None)
    if result["state"] in {"cancelling", "cancelled"}:
        state["index_cancel_requested"] = True
    elif result["state"] == "success":
        state["index_cancel_too_late"] = True
    else:
        state["index_cancel_not_accepted"] = True


def clear_index_cancel_state(state: dict) -> None:
    for key in (
        "index_cancel_requested",
        "index_cancel_too_late",
        "index_cancel_not_accepted",
        "index_job_unconfirmed_at",
        "index_job_retry_rerun_at",
    ):
        state.pop(key, None)


def dismiss_index_build_notices() -> None:
    st.session_state["index_build_notices"] = []


def remember_repository_selection() -> None:
    st.session_state["selected_repository"] = st.session_state["repository_selection"]


def request_repository_status_refresh() -> None:
    st.session_state["repository_status_refresh_requested"] = True


def api_index_snapshot_changed(client) -> bool:
    now = perf_counter()
    last_check = st.session_state.get("api_index_snapshot_checked_at", 0.0)
    if now - last_check < 5.0:
        return False
    st.session_state["api_index_snapshot_checked_at"] = now
    snapshot = client.index_snapshot_status()
    if snapshot == st.session_state.get("api_index_snapshot", {}):
        return False
    st.session_state["api_index_snapshot"] = snapshot
    return True


def hold_index_status_unknown(error: str) -> None:
    st.session_state["index_status_unknown"] = (
        error or "Index status unavailable.",
        perf_counter(),
    )


try:
    api = rag_api_client()
    api.ensure_session()
except (OSError, ValueError, APIClientError) as exc:
    stop_unavailable_scope()
    st.error(f"Repository API unavailable: {exc}")
    st.stop()

global_index_status_error = None
try:
    global_index_status = api.index_build_status()
except (OSError, ValueError, httpx.HTTPError, APIClientError) as exc:
    global_index_status = {"index_build_active": False, "progress": None}
    global_index_status_error = str(exc) or "Index status unavailable."

unknown_index_status = st.session_state.get("index_status_unknown")
if unknown_index_status:
    if perf_counter() - unknown_index_status[1] < 1.0:
        global_index_status_error = unknown_index_status[0]
    else:
        st.session_state.pop("index_status_unknown", None)
        unknown_index_status = None

search_method = st.session_state.get("search_method", "Semantic")
agent_mode = search_method == "Agent"
agent_context_selection = st.session_state.get(
    "agent_context_selection",
    NO_REPOSITORY_SCOPE,
)
if isinstance(agent_context_selection, str):
    legacy_status = st.session_state.get("last_repository_status")
    legacy_repositories = (
        legacy_status.get("repositories") if isinstance(legacy_status, dict) else None
    )
    unambiguous_legacy_none = (
        agent_context_selection == NO_REPOSITORY_SELECTION
        and isinstance(legacy_repositories, list)
        and all(
            isinstance(item, dict) and item.get("label") != NO_REPOSITORY_SELECTION
            for item in legacy_repositories
        )
    )
    agent_context_selection = (
        NO_REPOSITORY_SCOPE if unambiguous_legacy_none else ("legacy", agent_context_selection)
    )
if not (
    agent_context_selection in (NO_REPOSITORY_SCOPE, ("all",))
    or (
        isinstance(agent_context_selection, tuple)
        and len(agent_context_selection) == 2
        and agent_context_selection[0] in {"repository", "legacy"}
        and isinstance(agent_context_selection[1], str)
    )
):
    agent_context_selection = NO_REPOSITORY_SCOPE
refresh_repository_status = st.session_state.pop("repository_status_refresh_requested", False)
repository_status_skipped = (
    agent_mode
    and agent_context_selection == NO_REPOSITORY_SCOPE
    and st.session_state.get("repository_status_attempted", False)
    and not refresh_repository_status
)
repository_status_error = None
if repository_status_skipped:
    repository_status = st.session_state.get("last_repository_status") or {
        "repositories": [],
        "index_build_active": False,
    }
    repository_status_error = st.session_state.get("last_repository_status_error")
else:
    st.session_state["repository_status_attempted"] = True
    try:
        repository_status = api.repositories()
    except (OSError, ValueError, APIClientError) as exc:
        repository_status = st.session_state.get("last_repository_status") or {
            "repositories": [],
            "index_build_active": False,
        }
        repository_status_error = str(exc) or "Repository status unavailable."
        st.session_state["last_repository_status_error"] = repository_status_error
    else:
        st.session_state["last_repository_status"] = repository_status
        st.session_state.pop("last_repository_status_error", None)

try:
    if not repository_status_skipped:
        st.session_state["api_index_snapshot"] = {
            item["id"]: item.get("published_generation", item["index"].get("generation"))
            for item in repository_status["repositories"]
        }
        st.session_state["api_index_snapshot_checked_at"] = perf_counter()
    repositories = tuple(
        SimpleNamespace(
            identity=item["id"],
            label=item["label"],
            path=Path(),
            available=item["available"],
            url=None,
        )
        for item in repository_status["repositories"]
    )
    legacy = False
    display_labels = {item["id"]: item["label"] for item in repository_status["repositories"]}
except (KeyError, TypeError, ValueError) as exc:
    repository_status = {"repositories": [], "index_build_active": False}
    repository_status_error = repository_status_error or str(exc)
    if not repository_status_skipped:
        st.session_state["api_index_snapshot"] = {}
        st.session_state["api_index_snapshot_checked_at"] = perf_counter()
    repositories = ()
    legacy = False
    display_labels = {}
labels = {display_labels[repository.identity]: repository for repository in repositories}
options = (["All repositories"] if len(repositories) > 1 else []) + list(labels)
if not options:
    options = ["No repositories configured"]
repositories_by_id = {repository.identity: repository for repository in repositories}
agent_context_options = [
    NO_REPOSITORY_SCOPE,
    *([("all",)] if len(repositories) > 1 else []),
    *(("repository", repository.identity) for repository in repositories),
]
agent_context_unavailable = (
    agent_context_selection != NO_REPOSITORY_SCOPE
    and agent_context_selection not in agent_context_options
)
if agent_context_unavailable:
    agent_context_options.append(agent_context_selection)
agent_context_labels = {NO_REPOSITORY_SCOPE: AGENT_NO_REPOSITORY_LABEL}
for option in agent_context_options[1:]:
    if option == ("all",):
        agent_context_labels[option] = "All repositories"
        continue
    repository = repositories_by_id.get(option[1]) if option[0] == "repository" else None
    if option[0] == "repository":
        label = repository.label if repository is not None else "Unavailable"
        agent_context_labels[option] = agent_repository_display(option[1], label)
    else:
        agent_context_labels[option] = (
            f"Unknown legacy repository selection: {escape_display_text(option[1])}"
        )
st.session_state["agent_context_selection"] = agent_context_selection
repository_selection = st.session_state.get(
    "selected_repository",
    st.session_state.get("repository_selection"),
)
if repository_selection not in options:
    repository_selection = options[0]
st.session_state["repository_selection"] = repository_selection
if agent_mode:
    selection = agent_context_selection
    selected = repositories_by_id.get(selection[1]) if selection[0] == "repository" else None
    scope = (selected,) if selected is not None else repositories if selection == ("all",) else ()
    current_scope_label = (
        AGENT_NO_REPOSITORY_LABEL
        if selection == NO_REPOSITORY_SCOPE
        else agent_context_labels[selection]
    )
else:
    selection = repository_selection
    selected = labels.get(selection)
    scope = (selected,) if selected is not None else repositories
    current_scope_label = selection
states = st.session_state.setdefault("repository_index_states", {})
configured_repository_ids = {repository.identity for repository in repositories}
index_build_notices = st.session_state.setdefault("index_build_notices", [])
for repository_id in (
    set(states) - configured_repository_ids
    if not repository_status_error and not repository_status_skipped
    else set()
):
    removed_state = states[repository_id]
    if isinstance(removed_state, dict):
        label = removed_state.get("repository_label", repository_id)
        label = agent_repository_display(repository_id, label)
        if removed_state.get("pending_index_build_request"):
            index_build_notices.append(
                f"{label}: Pending refresh cancelled because the repository was removed."
            )
        index_job_id = removed_state.get("api_index_job")
        if index_job_id:
            try:
                cancelled_job = rag_api_client().cancel_job(index_job_id)
                if cancelled_job["state"] in {"cancelling", "cancelled"}:
                    index_build_notices.append(
                        f"{label}: Repository removed; index cancellation requested. "
                        "Backend termination is unconfirmed."
                    )
                elif cancelled_job["state"] == "running":
                    index_build_notices.append(
                        f"{label}: Repository removed; cancellation was not accepted, "
                        "and the index job is still running."
                    )
                else:
                    index_build_notices.append(
                        f"{label}: Repository removed; index job is {cancelled_job['state']}."
                    )
            except APIClientError as exc:
                index_build_notices.append(
                    f"{label}: Repository removed, but index-job cancellation could not be "
                    f"confirmed: {exc}"
                )
    states.pop(repository_id, None)
index_job_repositories = {repository.identity: repository for repository in repositories}
for repository_id, state in states.items():
    if isinstance(state, dict) and state.get("api_index_job"):
        index_job_repositories.setdefault(
            repository_id,
            SimpleNamespace(
                identity=repository_id,
                label=state.get("repository_label", repository_id),
                available=False,
                url=None,
            ),
        )
if repository_status_error:
    st.warning(
        "Repository status unavailable. Repository modes are disabled; "
        "Agent mode remains available."
    )
    st.caption(escape_markdown_text(repository_status_error))
elif repository_status_skipped:
    st.info("Agent mode with no repository does not refresh repository status automatically.")
    st.caption(
        "Use Refresh repository list in the sidebar to retry discovery or find new repositories."
    )
elif not repositories:
    st.error("No repositories found. Repository modes are disabled; Agent mode remains available.")


@st.fragment(run_every=1.0, key="global-index-build-progress")
def global_index_build_progress(render_state: list):
    global global_index_status, global_index_status_error
    try:
        status = rag_api_client().index_build_status()
    except (OSError, ValueError, httpx.HTTPError, APIClientError) as exc:
        if render_state[0]:
            global_index_status_error = str(exc) or "Index status unavailable."
        elif not render_state[1]:
            hold_index_status_unknown(str(exc))
            st.rerun(scope="app")
        return
    if render_state[0]:
        if unknown_index_status:
            return
        global_index_status = status
        global_index_status_error = None
    elif render_state[1] or status["index_build_active"] != render_state[2]:
        st.rerun(scope="app")
    if not status["index_build_active"]:
        return
    progress = status["progress"]
    status_label = (
        "Index cancellation requested"
        if (progress is not None and progress["state"] == "cancelling")
        or any(
            isinstance(state, dict)
            and state.get("api_index_job")
            and state.get("index_cancel_requested")
            for state in states.values()
        )
        else "Indexing in progress"
    )
    st.info(f"{status_label}. See the sidebar for details.")


# The first fragment call runs inline before the controls; later calls must rerun the app.
index_status_render_state = [True, False, False]
global_index_build_progress(index_status_render_state)
index_status_render_state[:] = [
    False,
    bool(global_index_status_error),
    global_index_status["index_build_active"],
]

api_index_build_active = bool(
    global_index_status_error or global_index_status.get("index_build_active", False)
)
index_build_in_progress = any(
    isinstance(state, dict) and state.get("api_index_job") for state in states.values()
)
pending_index_refresh = any(
    isinstance(state, dict) and state.get("pending_index_build_request")
    for state in states.values()
)
index_operation_active = bool(
    api_index_build_active or index_build_in_progress or pending_index_refresh
)
model_load_in_progress = bool(st.session_state.get("model_load_job_id"))

index_jobs = {}
index_job_errors = {}
for repository_id, repo_state in states.items():
    if isinstance(repo_state, dict) and repo_state.get("api_index_job"):
        try:
            index_jobs[repository_id] = rag_api_client().job(repo_state["api_index_job"])
        except APIClientError as exc:
            index_job_errors[repository_id] = exc

with st.bottom:
    with st.container(key="chat_composer", border=True):
        question_controls = st.empty()
        with st.container(key="composer_footer"):
            model_column, examples_column = st.columns([1.2, 1], gap="small")
            with model_column:
                model_selector = st.container(key="composer_model")
            with examples_column:
                example_controls = st.empty()

with st.sidebar:
    search_method = st.selectbox(
        "Search & answer mode",
        ("Semantic", "Keyword", "Hybrid", "Iterative", "Agent"),
        key="search_method",
        index=0,
        filter_mode=None,
        format_func=lambda value: {"Agent": "Agent (experimental)"}.get(value, value),
        help=(
            "Semantic uses existing vector search. Keyword matches literal text. "
            "Hybrid merges both rankings. Iterative starts with Hybrid results, then "
            "uses the selected model for up to three whole-term literal searches, "
            "including identifiers, and reranks candidates against the full question. "
            "It evaluates multiple sources within a four-model-call maximum. "
            "Stack questions consider generic manifest and UI-source "
            "evidence without assuming packages or filenames. Lockfiles may still be selected. "
            "Results and citations need inspection. "
            "Agent uses display-only tools and adds scoped read-only search with context; "
            "Iterative uses its existing bounded search-and-refine workflow. "
            "Agent defaults to no repository context and can use one or all selected "
            "repositories with current indexes."
        ),
    )
    agent_mode = search_method == "Agent"
    st.subheader("Context / repository")
    if agent_mode:
        selection = st.selectbox(
            "Repository",
            agent_context_options,
            key="agent_context_selection",
            format_func=lambda value: agent_context_labels[value],
            accept_new_options=False,
            filter_mode=None,
            disabled=(
                len(agent_context_options) == 1
                or (index_operation_active and not global_index_status_error)
            ),
            help=(
                "Agent defaults to no repository. Select one or all repositories to use "
                "their current indexes."
            ),
        )
        if selection == NO_REPOSITORY_SCOPE:
            st.button(
                "Refresh repository list",
                key="refresh_repository_list",
                icon=":material/refresh:",
                on_click=request_repository_status_refresh,
                help=(
                    "Repository discovery is not automatic in Agent mode with no repository. "
                    "Refresh to retry discovery or find newly configured repositories."
                ),
            )
        selected = repositories_by_id.get(selection[1]) if selection[0] == "repository" else None
        scope = (
            (selected,) if selected is not None else repositories if selection == ("all",) else ()
        )
        current_scope_label = (
            AGENT_NO_REPOSITORY_LABEL
            if selection == NO_REPOSITORY_SCOPE
            else agent_context_labels[selection]
        )
    else:
        selection = st.selectbox(
            "Repository",
            options,
            key="repository_selection",
            on_change=remember_repository_selection,
            accept_new_options=False,
            filter_mode=None,
            disabled=len(options) == 1 or index_operation_active,
            help=(
                "Select a repository to build its index, or query all repositories together. "
                "Selection is locked during index builds."
            ),
        )
        st.session_state["selected_repository"] = selection
        selected = labels.get(selection)
        scope = (selected,) if selected is not None else repositories
        current_scope_label = selection
    with st.expander("Chat history", expanded=False):
        st.caption(
            "Saved chats are local and unencrypted; anyone with app access can read or delete "
            "them. Earlier turns are never sent as model context."
        )
        has_unsaved_chat = _has_unsaved_chat()
        if has_unsaved_chat:
            st.warning(
                "This chat has unsaved turns. Save it first, or confirm before switching chats "
                "or starting a new one."
            )
            st.checkbox(
                "Confirm discarding unsaved chat changes",
                key="confirm_discard_unsaved_chat",
                disabled=(st.session_state.get("answer_job") is not None or index_operation_active),
            )
        history_controls_disabled = (
            st.session_state.get("answer_job") is not None
            or index_operation_active
            or (
                has_unsaved_chat and not st.session_state.get("confirm_discard_unsaved_chat", False)
            )
        )
        history_unreadable = False
        try:
            saved_conversations = local_chat_history.list_conversations()
        except (local_chat_history.ChatHistoryError, OSError, ValueError) as exc:
            saved_conversations = []
            history_unreadable = True
            st.error(f"Could not read local chat history: {exc}")
        if history_unreadable:
            st.checkbox(
                "Confirm removing the unreadable history file",
                key="confirm_remove_unreadable_history",
                disabled=history_controls_disabled,
            )
            st.button(
                "Remove unreadable history file",
                key="remove_unreadable_history",
                on_click=remove_unreadable_history,
                disabled=history_controls_disabled
                or not st.session_state.get("confirm_remove_unreadable_history", False),
                width="stretch",
            )
        elif saved_conversations:
            st.caption(
                f"Saved locally · {len(saved_conversations)} of "
                f"{local_chat_history.MAX_SAVED_CONVERSATIONS} conversations"
            )
            saved_by_id = {item["id"]: item for item in saved_conversations}
            if any(item["corrupt"] for item in saved_conversations):
                st.warning(
                    "Some saved chats cannot be restored. Delete the selected chat or clear "
                    "history to remove them."
                )
            if st.session_state.get("saved_chat_id") in saved_by_id:
                st.caption(
                    "Current chat: "
                    + escape_display_text(saved_by_id[st.session_state["saved_chat_id"]]["title"])
                )
            selected_chat_id = st.selectbox(
                "Saved conversations",
                options=list(saved_by_id),
                key="saved_chat_selection",
                format_func=lambda identity: (
                    f"{escape_display_text(saved_by_id[identity]['title'])} · "
                    f"{saved_by_id[identity]['updated_at'][:10]}"
                    f"{' · Unreadable' if saved_by_id[identity]['corrupt'] else ''}"
                ),
                disabled=history_controls_disabled,
            )
            if selected_chat_id != st.session_state.get("saved_chat_id"):
                st.caption(
                    "Selected chat title: "
                    + escape_display_text(saved_by_id[selected_chat_id]["title"])
                )
            open_column, delete_column = st.columns(2, gap="small")
            with open_column:
                st.button(
                    "Open chat",
                    key="open_saved_chat",
                    on_click=open_saved_chat,
                    disabled=history_controls_disabled,
                    width="stretch",
                )
            with delete_column:
                st.button(
                    "Delete chat",
                    key="delete_saved_chat",
                    on_click=delete_saved_chat,
                    disabled=history_controls_disabled,
                    width="stretch",
                )
            st.checkbox(
                "Confirm clearing all saved chats",
                key="confirm_clear_saved_chats",
                disabled=history_controls_disabled,
            )
            st.button(
                "Clear saved history",
                key="clear_saved_chats",
                on_click=clear_saved_chats,
                disabled=history_controls_disabled
                or not st.session_state.get("confirm_clear_saved_chats", False),
                width="stretch",
            )
        else:
            st.caption("No saved chats. Use Save chat in the conversation header.")
        notice = st.session_state.get("chat_history_notice")
        if notice:
            if notice["error"]:
                st.error(notice["message"])
            else:
                st.info(notice["message"])
    pending_refreshes = [
        (repository_id, state)
        for repository_id, state in states.items()
        if isinstance(state, dict) and state.get("pending_index_build_request")
    ]
    st.subheader("Model")
    answer_in_progress = st.session_state.get("answer_job") is not None
    if answer_in_progress:
        st.caption("Model controls become available after your current answer finishes.")
    if answer_in_progress:
        installed_models, model_error = st.session_state["last_model_status"]
    else:
        with st.spinner("Checking local model..."):
            api_model_status = {
                "configured": [],
                "installed": [],
                "error": None,
                "allocations": {},
            }
            try:
                api_model_status = rag_api_client().models()
                installed_models = api_model_status["installed"]
                model_error = api_model_status["error"]
                st.session_state["last_api_allocations"] = api_model_status.get(
                    "allocations",
                    {},
                )
            except (APIClientError, KeyError, ValueError) as exc:
                installed_models = []
                model_error = str(exc)
        st.session_state["last_model_status"] = (installed_models, model_error)
    if answer_in_progress:
        model_options = st.session_state.setdefault(
            "last_model_options",
            [],
        )
    else:
        model_options = api_model_status["configured"]
        st.session_state["last_model_options"] = model_options
    if not model_options:
        st.session_state["answer_model"] = ""
    elif st.session_state.get("answer_model") not in model_options:
        st.session_state["answer_model"] = model_options[0]
    with model_selector:
        answer_model = st.selectbox(
            "Answer model",
            model_options,
            key="answer_model",
            accept_new_options=False,
            filter_mode=None,
            disabled=answer_in_progress or model_load_in_progress,
            format_func=lambda model: (
                model
                if any(
                    normalize_model_name(model) == normalize_model_name(installed)
                    for installed in installed_models
                )
                else f"{model} (unavailable)"
            ),
            help=(
                "Choose a model configured by OLLAMA_MODEL or OLLAMA_MODELS. "
                "It must be installed in Ollama; this selector never downloads models."
            ),
            label_visibility="collapsed",
        )
    ready = not model_error and any(
        normalize_model_name(answer_model) == normalize_model_name(model)
        for model in installed_models
    )
    load_requested = st.button(
        "Load model",
        key="load_model",
        icon=":material/play_arrow:",
        help=(
            "Load the selected installed model into memory. This may unload another model; "
            "it does not download models."
        ),
        disabled=not ready or answer_in_progress or model_load_in_progress,
    )
    if model_error:
        st.warning("Could not retrieve installed models from Ollama.")
        st.caption("Check that Ollama is running, then select Recheck model.")
        st.text(model_error)
    elif not installed_models:
        st.warning(
            "No Ollama models are installed. Install a model or select one after it is available."
        )
        st.code(answer_model)
        st.caption(
            "Use the startup helper or `ollama pull MODEL` in Ollama, then select Recheck model."
        )
    elif not ready:
        st.warning(
            "The selected answer model is unavailable. Install it in Ollama or select an "
            "installed model."
        )
        st.code(answer_model)
        st.caption(
            "Use the startup helper or `ollama pull MODEL` in Ollama, then select Recheck model."
        )
    if load_requested and not answer_in_progress:
        st.session_state.pop("model_load_outcome", None)
        with st.spinner("Loading selected model..."):
            try:
                api_load_job = rag_api_client().load_model(answer_model)
                st.session_state["model_load_job_id"] = api_load_job["id"]
                st.session_state["model_load_job_model"] = answer_model
            except (httpx.HTTPError, ValueError, APIClientError) as exc:
                st.error("Could not load the selected model.")
                st.text(str(exc))
                if isinstance(exc, httpx.TimeoutException):
                    st.caption("After a timeout, the model may still finish loading in Ollama.")
            else:
                st.caption(
                    "Load request submitted. Current allocation is checked below "
                    "after Ollama reports status."
                )
        if RAG_API_URL and st.session_state.get("model_load_job_id"):
            st.session_state["model_load_started_at"] = perf_counter()
            st.rerun()
    if RAG_API_URL and st.session_state.get("model_load_job_id"):
        model_load_job_id = st.session_state["model_load_job_id"]

        def recheck_api_allocations():
            try:
                status = rag_api_client().recheck_models()
            except APIClientError as exc:
                st.session_state["last_api_allocations_error"] = str(exc)
            else:
                st.session_state["last_api_allocations"] = status.get("allocations", {})
                st.session_state.pop("last_api_allocations_error", None)

        @st.fragment(
            run_every=1.0,
            key=f"model_load_{model_load_job_id}",
        )
        def poll_model_load():
            try:
                model_load_job = rag_api_client().job(model_load_job_id)
            except APIClientError as exc:
                if exc.code in {"unknown_job", "result_expired"}:
                    st.session_state["model_load_outcome"] = {
                        "state": "failure",
                        "model": st.session_state.get("model_load_job_model", answer_model),
                        "message": (
                            "The model-load job expired or is no longer known. "
                            "Backend termination is unconfirmed."
                        ),
                    }
                    st.session_state.pop("model_load_job_id", None)
                    st.session_state.pop("model_load_job_model", None)
                    st.session_state.pop("model_load_started_at", None)
                    st.session_state.pop("model_load_cancelling", None)
                    st.rerun()
                st.caption(f"Could not refresh model-load status: {exc}")
                return
            state = model_load_job["state"]
            if state in {"running", "cancelling"}:
                if state == "cancelling":
                    st.session_state["model_load_cancelling"] = True
                else:
                    st.session_state.pop("model_load_cancelling", None)
                started = st.session_state.setdefault("model_load_started_at", perf_counter())
                elapsed = max(0.0, perf_counter() - started)
                st.caption(
                    "Cancellation requested; waiting for Ollama to respond."
                    if state == "cancelling"
                    else f"Loading selected model... {elapsed:.1f}s"
                )
            elif state == "success":
                recheck_api_allocations()
                st.session_state["model_load_outcome"] = {
                    "state": "success",
                    "model": st.session_state.get(
                        "model_load_job_model",
                        answer_model,
                    ),
                }
                st.session_state.pop("model_load_job_id", None)
                st.session_state.pop("model_load_job_model", None)
                st.session_state.pop("model_load_started_at", None)
                st.session_state.pop("model_load_cancelling", None)
                st.rerun()
            elif state in {"failure", "cancelled"}:
                error = model_load_job.get("error", {})
                message = error.get("message", "The model-load request failed.")
                recheck_api_allocations()
                st.session_state["model_load_outcome"] = {
                    "state": state,
                    "model": st.session_state.get(
                        "model_load_job_model",
                        answer_model,
                    ),
                    "message": message,
                }
                st.session_state.pop("model_load_job_id", None)
                st.session_state.pop("model_load_job_model", None)
                st.session_state.pop("model_load_started_at", None)
                st.session_state.pop("model_load_cancelling", None)
                st.rerun()

        poll_model_load()
        if st.session_state.get("model_load_job_id") == model_load_job_id and st.button(
            (
                "Cancelling model load..."
                if st.session_state.get("model_load_cancelling")
                else "Cancel model load"
            ),
            key=f"cancel_model_load_{model_load_job_id}",
            icon=":material/stop:",
            disabled=st.session_state.get("model_load_cancelling", False),
        ):
            try:
                cancellation = rag_api_client().cancel_job(model_load_job_id)
            except APIClientError as exc:
                st.error(f"Could not request model-load cancellation: {exc}")
            else:
                if cancellation["state"] in {"cancelling", "cancelled"}:
                    st.session_state["model_load_cancelling"] = True
                    st.rerun()
    outcome = st.session_state.get("model_load_outcome")
    if outcome:
        if outcome["state"] == "success":
            st.caption(f"Model load completed: {outcome['model']}.")
        elif outcome["state"] == "cancelled":
            st.caption("Model-load cancellation requested; backend termination is unconfirmed.")
        else:
            message = outcome.get("message", "Unknown error")
            st.error(f"Model load failed: {message}")
            if "timed out" in message.lower() or "timeout" in message.lower():
                st.caption("After a timeout, the model may still finish loading in Ollama.")
    allocation_status = st.empty()
    if ready:
        if RAG_API_URL:
            allocation = "Unknown"
            allocation_error = None
            allocation_map = st.session_state.get("last_api_allocations", {})
            if allocation_map:
                allocation_record = allocation_map.get(answer_model)
                if isinstance(allocation_record, dict):
                    allocation = allocation_record.get("allocation", "Unknown")
                    allocation_error = allocation_record.get("error")
            with allocation_status.container():
                st.caption(
                    f"Model allocation (last checked): {allocation}",
                    help=(
                        "Ollama's allocation may change as models load or unload. "
                        "Embeddings use CPU."
                    ),
                )
                if allocation_error:
                    st.text(f"Could not check model allocation: {allocation_error}")
                elif st.session_state.get("last_api_allocations_error"):
                    st.text(
                        "Could not check model allocation: "
                        + st.session_state["last_api_allocations_error"]
                    )
    if (
        st.button(
            "Recheck model",
            key="recheck_model",
            icon=":material/refresh:",
            use_container_width=True,
            disabled=answer_in_progress or model_load_in_progress,
        )
        and not answer_in_progress
        and not model_load_in_progress
    ):
        try:
            rag_api_client().recheck_models()
        except APIClientError as exc:
            st.error(f"Could not recheck models: {exc}")
        st.rerun()
    st.subheader("Index")
    for notice in index_build_notices:
        st.warning(escape_markdown_text(notice))
    if index_build_notices:
        st.button(
            "Dismiss index notices",
            key="dismiss_index_build_notices",
            on_click=dismiss_index_build_notices,
        )
    if global_index_status_error:
        st.warning("Could not retrieve global index-build status.")
        st.caption(escape_markdown_text(global_index_status_error))
    if global_index_status.get("index_build_active") and not any(
        isinstance(state, dict) and state.get("api_index_job") for state in states.values()
    ):

        @st.fragment(run_every=1.0, key="sidebar-global-index-progress")
        def sidebar_global_index_progress():
            try:
                status = rag_api_client().index_build_status()
            except APIClientError as exc:
                st.caption(f"Could not refresh index progress: {exc}")
                return
            if not status["index_build_active"]:
                return
            progress = status["progress"]
            if progress is None:
                st.caption("An index build is active; detailed progress is not available yet.")
                return
            label = escape_markdown_text(progress["repository_label"] or "Repository")
            phase = escape_markdown_text(progress["phase"])
            st.caption(
                f"{label}: {phase} {progress['completed']}/{progress['total']} "
                f"· {progress['elapsed']:.1f}s"
            )
            if progress["total"] > 0 and progress["completed"] <= progress["total"]:
                st.progress(
                    progress["completed"] / progress["total"],
                    text=f"{phase} {progress['completed']}/{progress['total']}",
                )

        sidebar_global_index_progress()
    index_status = st.container()
    for repository_id, state in states.items():
        if isinstance(state, dict) and state.pop("pending_index_build_cancelled", False):
            label = repository_markdown_display(
                repository_id,
                state.get("repository_label", repository_id),
                general=agent_mode,
            )
            st.info(f"{label}: Pending index refresh cancelled.")

    def render_pending_refresh(repository_id, pending_state):
        label = repository_markdown_display(
            repository_id,
            pending_state.get("repository_label", repository_id),
            general=agent_mode,
        )
        if st.session_state.get("answer_job") is not None:
            st.info(f"{label}: Refresh will start after your current answer finishes.")
        elif global_index_status_error:
            st.info(f"{label}: Refresh requested; index-build status is unavailable.")
        elif repository_status_error and repository_status_skipped:
            st.info(f"{label}: Refresh requested; repository status is unavailable.")
            st.caption("Use Refresh repository list to retry discovery.")
        elif api_index_build_active:
            st.info(f"{label}: Refresh requested; waiting for the current index build to finish.")
        else:
            st.info(f"{label}: Refresh requested; waiting for the index slot.")
        st.button(
            "Cancel pending refresh",
            key=f"cancel_pending_refresh_{repository_id}",
            on_click=cancel_pending_index_refresh,
            args=(repository_id,),
        )

    def render_active_index_build(repository_id, build_state):
        label = repository_markdown_display(
            repository_id,
            build_state.get("repository_label", repository_id),
            general=agent_mode,
        )
        if build_state.get("index_cancel_requested"):
            st.info(f"{label}: Index cancellation requested; waiting for the worker to stop.")
        elif build_state.get("index_cancel_too_late"):
            st.caption(f"{label}: Index build completed before cancellation.")
        elif build_state.get("index_cancel_not_accepted"):
            st.warning(f"{label}: Index cancellation was not accepted; the worker may continue.")
        else:
            if (
                index_jobs.get(repository_id, {}).get("state") == "running"
                and "index_job_unconfirmed_at" not in build_state
            ):
                st.info(f"{label}: Index build is running.")
            else:
                st.warning(f"{label}: Index build status is unconfirmed.")
        if not (
            build_state.get("index_cancel_requested") or build_state.get("index_cancel_too_late")
        ):
            st.button(
                "Cancel index build",
                key=f"cancel_sidebar_index_{build_state['api_index_job']}",
                on_click=cancel_active_index_build,
                args=(repository_id,),
            )

        progress_render_state = [True]

        @st.fragment(run_every=1.0, key=f"group_progress_{repository_id}")
        def repository_index_progress():
            if (
                index_jobs.get(repository_id, {}).get("state") not in {"running", "cancelling"}
                or "index_job_unconfirmed_at" in build_state
            ):
                return
            if progress_render_state[0]:
                progress_render_state[0] = False
                job = index_jobs[repository_id]
            else:
                try:
                    job = rag_api_client().job(build_state["api_index_job"])
                except APIClientError as exc:
                    st.caption(f"Could not refresh index progress: {exc}")
                    return
            if job["state"] not in {"running", "cancelling"}:
                return
            progress = job.get("progress")
            if not isinstance(progress, dict):
                return
            phase = escape_markdown_text(str(progress.get("phase", "Starting")))
            completed = progress.get("completed")
            total = progress.get("total")
            if (
                type(completed) is int
                and type(total) is int
                and 0 <= completed <= total
                and total > 0
            ):
                st.progress(completed / total, text=f"{phase} {completed}/{total}")
            else:
                st.caption(f"Index build: {phase}")

        repository_index_progress()

    all_scope_ids = (
        {repository.identity for repository in scope}
        if selection in ("All repositories", ("all",))
        else set()
    )
    for repository_id, pending_state in pending_refreshes:
        if repository_id not in all_scope_ids:
            render_pending_refresh(repository_id, pending_state)
    for repository_id, build_state in states.items():
        if (
            repository_id not in all_scope_ids
            and isinstance(build_state, dict)
            and build_state.get("api_index_job")
        ):
            render_active_index_build(repository_id, build_state)
    build_requested = st.button(
        "Build / refresh index",
        key="refresh_index",
        icon=":material/refresh:",
        use_container_width=True,
        disabled=(
            selected is None
            or not selected.available
            or bool(repository_status_error)
            or st.session_state.get("answer_job") is not None
            or index_operation_active
        ),
    )
    if selected is not None or selection in ("All repositories", ("all",)):
        if st.session_state.get("answer_job"):
            st.caption("Index actions become available after your current answer finishes.")
    if agent_mode and selection == NO_REPOSITORY_SCOPE:
        st.caption("No repository selected. Agent mode does not require an index.")
    elif agent_mode and selection != ("all",) and selected is None:
        st.error(
            "The selected Agent repository is unavailable. Choose another repository "
            "or explicitly select No repository."
        )
    elif selected is None:
        if not repositories:
            st.caption("No repository is configured. Agent mode remains available.")

for repository in repositories:
    states.setdefault(repository.identity, {})

requested_id = st.session_state.pop("requested_repository_index_refresh", None)
requested_repository = repositories_by_id.get(requested_id)
if (
    selected is None
    and selection in ("All repositories", ("all",))
    and requested_repository is not None
    and requested_repository.available
    and not repository_status_error
    and not pending_index_refresh
):
    build_requested = True
    build_repository = requested_repository
else:
    build_repository = selected

api_index = next(
    (
        item["index"]
        for item in repository_status["repositories"]
        if selected is not None and item["id"] == selected.identity
    ),
    {"state": "missing"},
)
if build_repository is not None and build_repository.available and not repository_status_error:
    state = states[build_repository.identity]
    build_index_status = next(
        (
            item["index"]
            for item in repository_status["repositories"]
            if item["id"] == build_repository.identity
        ),
        {"state": "missing"},
    )
    build_should_be_requested = build_requested or (
        selected is not None
        and search_method != "Agent"
        and build_index_status["state"] == "missing"
        and not state.get("initial_index_attempted", False)
    )
    if (
        build_should_be_requested
        and (
            api_index_build_active
            or index_build_in_progress
            or (build_requested and st.session_state.get("answer_job") is not None)
        )
        and not state.get("api_index_job")
    ):
        state["waiting_for_index_build"] = True
        if build_requested:
            state["pending_index_build_request"] = True
            state["repository_label"] = build_repository.label
            st.rerun()
    should_build_index = (
        st.session_state.get("answer_job") is None
        and not index_build_in_progress
        and not api_index_build_active
        and build_should_be_requested
    )
else:
    should_build_index = False

if should_build_index:
    state.pop("waiting_for_index_build", None)
    state["initial_index_attempted"] = True
    try:
        api_job = rag_api_client().start_index_build(build_repository.identity)
        state["api_index_job"] = api_job["id"]
        state.pop("index_build_error", None)
        state.pop("last_scan_skipped", None)
        clear_index_cancel_state(state)
        state["repository_label"] = build_repository.label
        st.info("Index build started. Track progress in the repository status.")
        st.rerun()
    except (
        OSError,
        RuntimeError,
        ValueError,
        httpx.HTTPError,
        APIClientError,
    ) as exc:
        if isinstance(exc, APIClientError) and exc.code == "busy":
            state["waiting_for_index_build"] = True
            if build_requested:
                state["pending_index_build_request"] = True
                state["repository_label"] = build_repository.label
            st.rerun()
        state.pop("last_scan_skipped", None)
        state["index_build_error"] = str(exc)

first_index_build = bool(
    selected is not None
    and selected.available
    and api_index["state"] == "missing"
    and (
        states[selected.identity].get("api_index_job")
        or states[selected.identity].get("waiting_for_index_build")
    )
    and st.session_state.get("answer_job") is None
)
if first_index_build:
    state = states[selected.identity]
    if state.get("api_index_job"):
        if (
            index_jobs.get(selected.identity, {}).get("state") in {"running", "cancelling"}
            and "index_job_unconfirmed_at" not in state
        ):
            st.subheader("Building index")
            st.caption("Progress and cancellation controls are in the sidebar.")
        else:
            st.subheader("Index build status unconfirmed")
            st.caption(
                "The job status is unavailable; you can request cancellation in the sidebar."
            )
    else:
        st.subheader("Waiting to build index")
        selected_label = repository_markdown_display(
            selected.identity,
            selected.label,
            general=agent_mode,
        )
        if global_index_status_error:
            st.info(f"{selected_label}: Index-build status is unavailable; waiting to retry.")
        else:
            st.info(
                f"{selected_label}: Another index build is running. "
                "The repository's index will be checked when it finishes."
            )

if RAG_API_URL:
    if api_index_build_active or any(
        state.get("waiting_for_index_build") for state in states.values()
    ):

        @st.fragment(run_every=1.0, key="wait-for-index-build-slot")
        def wait_for_index_build_slot():
            try:
                client = rag_api_client()
                index_is_active = client.index_build_active()
            except APIClientError as exc:
                if not global_index_status_error:
                    hold_index_status_unknown(str(exc))
                    st.rerun()
                return
            if global_index_status_error:
                now = perf_counter()
                if now - st.session_state.get("index_status_recovery_rerun_at", 0.0) >= 1.0:
                    st.session_state["index_status_recovery_rerun_at"] = now
                    st.rerun()
                return
            if index_is_active != global_index_status["index_build_active"]:
                if index_is_active:
                    hold_index_status_unknown("Index activity changed; waiting for confirmation.")
                    st.rerun()
                st.caption("Waiting for the index slot to be confirmed.")
                return
            if index_is_active:
                if not (agent_mode and selection == NO_REPOSITORY_SCOPE):
                    try:
                        if api_index_snapshot_changed(client):
                            st.rerun()
                    except APIClientError as exc:
                        st.caption(f"Could not check published index generations: {exc}")
                return
            current_repositories = {}
            pending_requests = any(
                state.get("waiting_for_index_build") and state.get("pending_index_build_request")
                for state in states.values()
            )
            if pending_requests and st.session_state.get("answer_job") is not None:
                st.caption("Refresh will start after your current answer finishes.")
                return
            if pending_requests and repository_status_error:
                st.caption("Refresh is waiting for repository status to become available.")
                if not repository_status_skipped:
                    now = perf_counter()
                    if (
                        now - st.session_state.get("repository_status_recovery_rerun_at", 0.0)
                        >= 1.0
                    ):
                        st.session_state["repository_status_recovery_rerun_at"] = now
                        st.rerun()
                return
            if pending_requests:
                current_repositories = {
                    item["id"]: item for item in repository_status.get("repositories", [])
                }
            for repository_id, repo_state in states.items():
                if not repo_state.pop("waiting_for_index_build", False):
                    continue
                if repo_state.pop("pending_index_build_request", False):
                    current_repository = current_repositories.get(repository_id)
                    repo_label = (
                        current_repository.get("label")
                        if current_repository is not None
                        else repo_state.get("repository_label", repository_id)
                    )
                    if st.session_state.get("answer_job") is not None:
                        repo_state["waiting_for_index_build"] = True
                        repo_state["pending_index_build_request"] = True
                        st.caption("Refresh will start after your current answer finishes.")
                        return
                    try:
                        api_job = client.start_index_build(repository_id)
                    except APIClientError as exc:
                        if exc.code == "busy":
                            repo_state["waiting_for_index_build"] = True
                            repo_state["pending_index_build_request"] = True
                            st.caption(
                                f"{escape_markdown_text(repo_label)}: Another build started; "
                                "the refresh remains pending."
                            )
                            return
                        repo_state.pop("last_scan_skipped", None)
                        repo_state["index_build_error"] = str(exc)
                        notices = st.session_state.setdefault("index_build_notices", [])
                        notices.append(f"{repo_label}: Queued refresh could not start: {exc}")
                        continue
                    repo_state["api_index_job"] = api_job["id"]
                    repo_state.pop("index_build_error", None)
                    repo_state.pop("last_scan_skipped", None)
                    clear_index_cancel_state(repo_state)
                    repo_state["repository_label"] = repo_label
                    repo_state["initial_index_attempted"] = True
                    st.rerun()
                repo_state.pop("initial_index_attempted", None)
            st.rerun()

        wait_for_index_build_slot()

    if (
        not (agent_mode and selection == NO_REPOSITORY_SCOPE)
        and not api_index_build_active
        and not any(state.get("waiting_for_index_build") for state in states.values())
    ):

        @st.fragment(run_every=1.0, key="watch-global-index-build")
        def watch_global_index_build():
            try:
                if api_index_snapshot_changed(rag_api_client()):
                    st.rerun()
            except APIClientError as exc:
                st.caption(f"Could not check published index generations: {exc}")

        watch_global_index_build()

    for repository in index_job_repositories.values():
        state = states[repository.identity]
        repository_label = repository_markdown_display(
            repository.identity,
            repository.label,
            general=agent_mode,
        )
        api_job_id = state.get("api_index_job")
        if api_job_id:
            try:
                if repository.identity in index_job_errors:
                    raise index_job_errors[repository.identity]
                api_job = index_jobs[repository.identity]
                if api_job["state"] in {"running", "cancelling"}:

                    @st.fragment(
                        run_every=0.5,
                        key=f"poll_index_{api_job_id}",
                    )
                    def poll_index_job(
                        job_id=api_job_id,
                        repo_state=state,
                        repo_label=repository_label,
                        repo_id=repository.identity,
                    ):
                        try:
                            polled_job = rag_api_client().job(job_id)
                        except APIClientError as exc:
                            if exc.code in {"unknown_job", "result_expired"}:
                                repo_state["index_build_error"] = (
                                    "The index job expired or is no longer known. "
                                    "Backend termination is unconfirmed."
                                )
                                repo_state.pop("api_index_job", None)
                                clear_index_cancel_state(repo_state)
                                st.rerun()
                            now = perf_counter()
                            last_failure = repo_state.get("index_job_unconfirmed_at")
                            if last_failure is None or now - last_failure >= 1.0:
                                repo_state["index_job_unconfirmed_at"] = now
                                st.rerun()
                            st.caption(f"Could not refresh index status: {exc}")
                            return
                        unconfirmed_at = repo_state.get("index_job_unconfirmed_at")
                        if (
                            unconfirmed_at is not None
                            and perf_counter() - unconfirmed_at >= 1.0
                            and polled_job["state"] in {"running", "cancelling"}
                        ):
                            repo_state.pop("index_job_unconfirmed_at", None)
                            st.rerun()
                        if polled_job["state"] == "running":
                            return
                        elif polled_job["state"] == "cancelling":
                            return
                        if polled_job["state"] == "success":
                            repo_state.pop("last_scan_skipped", None)
                            repo_state.pop("api_index_job", None)
                            clear_index_cancel_state(repo_state)
                            repo_state.pop("initial_index_attempted", None)
                            st.success(f"{repo_label}: Index ready.")
                            st.rerun()
                        elif polled_job["state"] in {"failure", "cancelled"}:
                            record_index_skips(repo_state, polled_job)
                            error = polled_job.get("error", {})
                            if polled_job["state"] == "cancelled":
                                repo_state["index_build_error"] = "Index build cancelled."
                            else:
                                repo_state["index_build_error"] = error.get(
                                    "message",
                                    "Index build failed.",
                                )
                            repo_state.pop("api_index_job", None)
                            clear_index_cancel_state(repo_state)
                            st.rerun()

                    poll_index_job()
                elif api_job["state"] == "success":
                    state.pop("last_scan_skipped", None)
                    state.pop("api_index_job", None)
                    clear_index_cancel_state(state)
                    state.pop("initial_index_attempted", None)
                    st.success(f"{repository_label}: Index ready.")
                    st.rerun()
                elif api_job["state"] in {"failure", "cancelled"}:
                    record_index_skips(state, api_job)
                    error = api_job.get("error", {})
                    if api_job["state"] == "cancelled":
                        state["index_build_error"] = "Index build cancelled."
                    else:
                        state["index_build_error"] = error.get(
                            "message",
                            "Index build failed.",
                        )
                    state.pop("api_index_job", None)
                    clear_index_cancel_state(state)
                    st.rerun()
            except APIClientError as exc:
                if exc.code in {"unknown_job", "result_expired"}:
                    state["index_build_error"] = (
                        "The index job expired or is no longer known. "
                        "Backend termination is unconfirmed."
                    )
                    state.pop("api_index_job", None)
                    clear_index_cancel_state(state)
                    st.rerun()
                else:

                    @st.fragment(run_every=1.0, key=f"retry_index_{api_job_id}")
                    def retry_index_status(
                        job_id=api_job_id, repo_label=repository_label, repo_state=state
                    ):
                        try:
                            rag_api_client().job(job_id)
                        except APIClientError as retry_exc:
                            if retry_exc.code in {"unknown_job", "result_expired"}:
                                repo_state["index_build_error"] = (
                                    "The index job expired or is no longer known. "
                                    "Backend termination is unconfirmed."
                                )
                                repo_state.pop("api_index_job", None)
                                clear_index_cancel_state(repo_state)
                                st.rerun()
                            st.error(
                                f"{repo_label}: Could not refresh index status: "
                                f"{escape_markdown_text(str(retry_exc))}"
                            )
                            return
                        now = perf_counter()
                        if now - repo_state.get("index_job_retry_rerun_at", 0.0) >= 1.0:
                            repo_state["index_job_retry_rerun_at"] = now
                            st.rerun()

                    retry_index_status()

loaded = []
loaded_generations = []
index_is_stale = False
loaded_bytes = 0
with index_status:
    for repository in scope:
        if RAG_API_URL:
            repository_label = repository_markdown_display(
                repository.identity,
                repository.label,
                general=agent_mode,
            )
            state = states[repository.identity]
            item = next(
                (
                    status
                    for status in repository_status["repositories"]
                    if status["id"] == repository.identity
                ),
                None,
            )
            with st.container(border=len(scope) > 1, key=f"index_group_{repository.identity}"):
                if len(scope) > 1:
                    st.caption(repository_label)
                if repository.identity in all_scope_ids:
                    if state.get("pending_index_build_request"):
                        render_pending_refresh(repository.identity, state)
                    if state.get("api_index_job"):
                        render_active_index_build(repository.identity, state)
                if item is None:
                    st.error(f"{repository_label}: Repository unavailable.")
                    continue
                index_state = item["index"]
                if state.get("index_build_error"):
                    if state["index_build_error"] == "Index build cancelled.":
                        st.warning(f"{repository_label}: Index build cancelled.")
                    else:
                        st.error(
                            f"{repository_label}: Index build failed: "
                            f"{escape_markdown_text(state['index_build_error'])}"
                        )
                    if state.get("last_scan_skipped"):
                        failed_skips_label = "Files skipped during this build"
                        if len(scope) > 1:
                            failed_skips_label += f" · {repository_label}"
                        with st.expander(failed_skips_label):
                            for skipped_file in state["last_scan_skipped"]:
                                st.text(skipped_file)
                if not item["available"]:
                    st.error(
                        f"{repository_label}: Repository not synced. Run repository-sync "
                        "for this repository."
                    )
                elif index_state["state"] == "missing":
                    if state.get("waiting_for_index_build"):
                        if global_index_status_error:
                            st.info(f"{repository_label}: Index-build status is unavailable.")
                        else:
                            st.info(
                                f"{repository_label}: Waiting for another index build to finish."
                            )
                    elif selected is None:
                        st.info(f"{repository_label}: Index not built. Use Build index below.")
                    else:
                        st.info(
                            f"{repository_label}: Index not built. Select this repository "
                            "and Build / refresh index."
                        )
                elif index_state["state"] == "stale":
                    index_is_stale = True
                    st.warning(
                        f"{repository_label}: Repository files changed. "
                        "Build / refresh its index before asking."
                    )
                    if index_state.get("skipped_file_count", 0):
                        st.caption(
                            f"Last index: {index_state['skipped_file_count']} files skipped."
                        )
                elif index_state["state"] in {"incompatible", "unavailable"}:
                    st.error(
                        f"{repository_label}: Index unavailable or incompatible. "
                        "Refresh it explicitly."
                    )
                elif index_state["state"] == "ready":
                    loaded.append((repository, None, None, {}))
                    loaded_generations.append((repository.identity, index_state["generation"]))
                    with st.container(horizontal=True, gap="small"):
                        st.badge("Index ready", icon=":material/check_circle:", color="green")
                        if index_state.get("skipped_file_count", 0):
                            st.badge(
                                f"{index_state['skipped_file_count']} files skipped",
                                icon=":material/warning:",
                                color="orange",
                            )
                if index_state["state"] in {"ready", "stale"}:
                    if index_state.get("created_at"):
                        st.caption(f"Indexed: {escape_markdown_text(index_state['created_at'])}")
                    skipped_files = index_state.get("skipped_files", [])
                    if skipped_files:
                        with st.expander("Skipped files"):
                            for skipped_file in skipped_files:
                                st.text(skipped_file)
                            if index_state.get("skipped_files_truncated"):
                                st.caption("Additional skipped-file details were omitted.")
                    refresh_summary = index_state.get("refresh_summary")
                    if isinstance(refresh_summary, dict):
                        st.caption(
                            "Latest refresh: "
                            f"{refresh_summary.get('unchanged_files', 0)} unchanged · "
                            f"{refresh_summary.get('new_or_modified_files', 0)} new or modified · "
                            f"{refresh_summary.get('removed_or_ineligible_files', 0)} "
                            "removed or skipped"
                        )
                if selected is None and selection in ("All repositories", ("all",)):
                    st.button(
                        "Build index" if index_state["state"] == "missing" else "Refresh index",
                        key=f"refresh_index_{repository.identity}",
                        icon=":material/refresh:",
                        use_container_width=True,
                        disabled=(
                            not repository.available
                            or bool(repository_status_error)
                            or st.session_state.get("answer_job") is not None
                            or index_operation_active
                        ),
                        on_click=request_repository_index_refresh,
                        args=(repository.identity,),
                    )
            continue

if first_index_build and search_method != "Agent":
    if not ready:
        st.info(
            "Ask is unavailable until the model is ready. Select an installed model in the "
            "composer or recheck model availability in the sidebar."
        )
    st.stop()

if selected is not None and selected.available and api_index["state"] == "missing":
    build_error = states[selected.identity].get("index_build_error")
    if build_error == "Index build cancelled.":
        st.warning("Index build cancelled. Use the sidebar to retry.")
    elif build_error:
        st.error(
            f"Index build failed: {escape_markdown_text(build_error)}. Use the sidebar to retry."
        )

scope_ready = len(loaded) == len(scope)
agent_mode = search_method == "Agent"
agent_context_requires_repository = agent_mode and selection != NO_REPOSITORY_SCOPE
repository_scope_required = not agent_mode or agent_context_requires_repository
scope_ready = scope_ready and not repository_status_error and not agent_context_unavailable
if index_is_stale and repository_scope_required:
    if "last_search_failure" in st.session_state:
        for key in (
            "last_search_failure",
            "last_search_failure_scope",
            "last_search_failure_scope_key",
            "last_search_failure_request",
            "last_failed_iterative_details",
            "last_failed_agent_details",
            "last_agent_details",
        ):
            st.session_state.pop(key, None)
if global_index_status.get("index_build_active") and not global_index_status_error:
    if not ready:
        st.info(
            "Ask is unavailable until the model is ready. Select an installed model in the "
            "composer or recheck model availability in the sidebar."
        )
elif index_is_stale and repository_scope_required:
    if selected is None:
        st.warning("Repository files changed. Build / refresh each affected index in the sidebar.")
    else:
        selected_label = repository_markdown_display(
            selected.identity,
            selected.label,
            general=agent_mode,
        )
        st.warning(
            f"Repository files changed for {selected_label}. Open the sidebar and "
            "build / refresh its index before asking again."
        )
    if "last_question_timings" in st.session_state and not st.session_state.get("answer_job"):
        st.caption(
            "Latest question timing (may be from another scope): "
            + timing_summary(st.session_state["last_question_timings"])
        )
elif not scope_ready and repository_scope_required:
    st.info("Ask is unavailable. Open the sidebar to check the index or build it.")
elif not ready:
    st.info(
        "Ask is unavailable until the model is ready. Select an installed model in the "
        "composer or recheck model availability in the sidebar."
    )
elif (
    pending_index_refresh
    and repository_scope_required
    and st.session_state.get("answer_job") is None
):
    st.info(
        "Ask is unavailable while a refresh is pending. "
        "Cancel it in the sidebar or wait for it to start."
    )
elif (
    index_operation_active
    and repository_scope_required
    and st.session_state.get("answer_job") is None
):
    if global_index_status_error:
        st.info("Ask is unavailable while index-build status is unavailable.")
    elif not global_index_status.get("index_build_active") and any(
        isinstance(item, dict)
        and item.get("api_index_job")
        and (
            index_jobs.get(repository_id, {}).get("state") != "running"
            or "index_job_unconfirmed_at" in item
        )
        for repository_id, item in states.items()
    ):
        st.info("Ask is unavailable while the index build status is unconfirmed.")
    else:
        st.info("Ask is unavailable while an index build is running.")

job = st.session_state.get("answer_job")
current_scope_key = (
    NO_REPOSITORY_SCOPE
    if agent_mode and selection == NO_REPOSITORY_SCOPE
    else (
        "all" if selected is None else "repositories",
        tuple(sorted(repository.identity for repository in scope)),
    )
)
if job:
    job_scope_key = job.get("scope_key")
    if job_scope_key is None:
        pinned_ids = tuple(sorted(repository_id for repository_id, _ in job["generations"]))
        job_scope_key = (
            ("all" if len(pinned_ids) > 1 else "repositories", pinned_ids)
            if pinned_ids or job["method"] != "Agent"
            else NO_REPOSITORY_SCOPE
        )
        job["scope_key"] = job_scope_key
    job_requires_repository = job_scope_key != NO_REPOSITORY_SCOPE
    if job["method"] == "Agent":
        job["scope"] = agent_scope_display(job["scope"], job_scope_key)
if job and (
    current_scope_key != job_scope_key
    or (job_requires_repository and (loaded_generations != job["generations"] or not scope_ready))
):
    job["scope_invalidated"] = True
    job["discarded"] = True
    if not job["cancelled"]:
        job["cancelled"] = True
        try:
            rag_api_client().cancel_job(job["job_id"])
        except APIClientError:
            pass
        st.session_state["answer_notice"] = (
            "The scope or index changed; cancellation requested and the answer will be "
            "discarded. Backend termination is unconfirmed."
        )


ANSWER_DISPLAY_KEYS = (
    "last_answer",
    "last_answer_generations",
    "last_answer_scope_key",
    "last_agent_output_details",
    "last_iterative_details",
    "last_iterative_evidence",
    "last_iterative_incomplete_lines",
    "last_question_timings",
    "last_question_timing_request",
    "last_question_timing_scope_key",
)


def record_chat_turn(
    job: dict, outcome: str, api_job: dict | None = None, error: str | None = None
):
    if job.get("chat_recorded"):
        return
    api_job = api_job or {}
    progress = api_job.get("progress", {})
    result = api_job.get("result", {})
    display = (
        {key: st.session_state[key] for key in ANSWER_DISPLAY_KEYS if key in st.session_state}
        if outcome == "answered"
        else {}
    )
    sequence = st.session_state.get("chat_sequence", 0) + 1
    discarded = bool(
        job.get("scope_invalidated") or job.get("discarded") and not job.get("stop_requested")
    )
    turn = {
        "id": sequence,
        "question": job["question"],
        "method": job["method"],
        "model": job["model"],
        "scope": job["scope"],
        "scope_key": job.get("scope_key"),
        "generations": job.get("generations", []),
        "outcome": outcome,
        "error": error,
        "discarded": discarded,
        "details": result.get("details", {})
        if outcome == "answered"
        else {}
        if discarded
        else progress.get("details", {}),
        "timings": st.session_state.get("last_question_timings", {}),
        "display": display,
    }
    history = st.session_state.setdefault("chat_history", [])
    history.append(deepcopy(turn))
    st.session_state["chat_history"] = history[-MAX_CHAT_TURNS:]
    st.session_state["chat_sequence"] = sequence
    st.session_state.pop("confirm_discard_unsaved_chat", None)
    persist_saved_chat()
    st.session_state.pop("agent_mermaid_cache", None)
    st.session_state.pop("mermaid_preview_cache", None)
    job["chat_recorded"] = True


def clear_chat() -> None:
    if _has_unsaved_chat() and not st.session_state.get("confirm_discard_unsaved_chat", False):
        _history_notice(
            "Save this chat or confirm discarding it before starting a new chat.",
            error=True,
        )
        return
    for key in (
        *ANSWER_DISPLAY_KEYS,
        "last_search_failure",
        "last_search_failure_scope",
        "last_search_failure_scope_key",
        "last_search_failure_request",
        "last_failed_iterative_details",
        "last_failed_agent_details",
        "last_failed_agent_output_details",
        "last_failed_agent_output_scope",
        "last_failed_agent_output_scope_key",
        "last_agent_details",
        "answer_notice",
        "latest_answer_attempt",
        "restore_question",
        "mermaid_preview_cache",
        "agent_mermaid_cache",
    ):
        st.session_state.pop(key, None)
    st.session_state["chat_history"] = []
    st.session_state["chat_sequence"] = 0
    st.session_state["question_input"] = ""
    st.session_state.pop("saved_chat_id", None)
    st.session_state.pop("saved_chat_title", None)
    st.session_state.pop("saved_chat_revision", None)
    st.session_state.pop("chat_history_notice", None)
    st.session_state.pop("saved_chat_update_failed", None)
    st.session_state.pop("chat_history_save_failed", None)
    st.session_state.pop("confirm_discard_unsaved_chat", None)


def select_example_prompt(example: str) -> None:
    st.session_state["question_input"] = example
    st.session_state.pop("restore_question", None)
    st.session_state["example_prompts_revision"] = (
        st.session_state.get("example_prompts_revision", 0) + 1
    )


@st.fragment(run_every=0.5 if job else None, key="question_panel")
def question_panel():
    job = st.session_state.get("answer_job")
    if job is not None:
        if job.get("api"):
            try:
                api_job = rag_api_client().job(job["job_id"])
                if api_job["state"] in {"running", "cancelling"}:
                    job["cancelled"] = api_job["state"] == "cancelling"
            except APIClientError as exc:
                if exc.code in {"unknown_job", "result_expired"}:
                    st.session_state["latest_answer_attempt"] = "failed"
                    st.session_state["last_search_failure"] = str(exc)
                    st.session_state["last_search_failure_scope"] = job["scope"]
                    st.session_state["last_search_failure_scope_key"] = (
                        job_scope_key if job["method"] == "Agent" else None
                    )
                    st.session_state["last_search_failure_request"] = (
                        job["scope"],
                        job["method"],
                        job["model"],
                        job["question"],
                    )
                    st.session_state["answer_notice"] = (
                        "The active answer job expired or is no longer known."
                    )
                    record_chat_turn(job, "failed", error=str(exc))
                    st.session_state.pop("answer_job", None)
                    st.rerun()
                st.session_state["answer_notice"] = str(exc)
        st.session_state["question_input"] = job["question"]
    elif "restore_question" in st.session_state:
        st.session_state["question_input"] = st.session_state.pop("restore_question")
    with example_controls.container():
        with st.popover(
            "Example prompts",
            icon=":material/info:",
            key=f"example_prompts_{st.session_state.get('example_prompts_revision', 0)}",
            disabled=job is not None,
        ):
            st.caption("Selecting an example replaces your draft; edit it before asking.")
            for example in (
                GENERAL_EXAMPLE_PROMPTS
                if not repository_scope_required
                else REPOSITORY_EXAMPLE_PROMPTS
            ):
                st.button(
                    example,
                    key=f"example_prompt_{example}",
                    on_click=select_example_prompt,
                    args=(example,),
                    disabled=job is not None,
                    width="stretch",
                )
    with question_controls.container():
        with st.container(key="question_design"):
            with st.container(key="question_box"):
                question_column, button_column = st.columns([8, 1], vertical_alignment="center")
                with question_column:
                    question = st.text_area(
                        "Question",
                        key="question_input",
                        placeholder=(
                            "Ask an ordinary question, e.g. show me hello world in HTML."
                            if not repository_scope_required
                            else "How does Instrumentation receive telemetry?"
                        ),
                        height=68,
                        max_chars=MAX_QUESTION_CHARS,
                        label_visibility="collapsed",
                        disabled=job is not None,
                    )
                with button_column:
                    submitted = st.button(
                        "Stopping..." if job and job["cancelled"] else "Stop" if job else "Ask",
                        key="question_submit",
                        shortcut="Ctrl+Enter" if job is None else None,
                        type="primary",
                        icon=":material/stop:" if job else ":material/send:",
                        use_container_width=True,
                        help=(
                            "Stop the current answer."
                            if job
                            else "Ask (Ctrl+Enter): submit the question from anywhere."
                        ),
                        disabled=(
                            job["cancelled"]
                            if job
                            else not ready
                            or (
                                repository_scope_required
                                and (
                                    not repositories
                                    or not scope_ready
                                    or index_operation_active
                                    or index_is_stale
                                )
                            )
                        ),
                    )

    if submitted and job:
        if job.get("api"):
            try:
                cancel_result = rag_api_client().cancel_job(job["job_id"])
            except APIClientError as exc:
                st.session_state["answer_notice"] = str(exc)
                st.error(f"Could not request cancellation: {exc}")
            else:
                if cancel_result["state"] in {"cancelling", "cancelled"}:
                    job["cancelled"] = True
                    job["discarded"] = True
                    job["stop_requested"] = True
                    st.session_state["answer_notice"] = (
                        "Cancellation requested. Backend termination is unconfirmed; "
                        "waiting for the API worker to finish."
                    )
                # If the API already completed the job, cancellation was too late;
                # the completed result remains eligible for promotion.
        st.rerun()

    if submitted and not job:
        if not question.strip():
            st.error("Enter a question before selecting Ask.")
            return
        if len(question) > MAX_QUESTION_CHARS:
            st.error(f"Questions can contain at most {MAX_QUESTION_CHARS:,} characters.")
            return
        if agent_context_requires_repository and selection != ("all",) and selected is None:
            st.error(
                "The selected Agent repository is unavailable. Select No repository "
                "or a configured repository."
            )
            return

        st.session_state["restore_question"] = question
        for key in (
            "last_search_failure",
            "last_search_failure_scope",
            "last_search_failure_scope_key",
            "last_search_failure_request",
            "last_failed_iterative_details",
            "last_failed_agent_details",
            "last_failed_agent_output_details",
            "last_failed_agent_output_scope",
            "last_failed_agent_output_scope_key",
            "last_agent_details",
            "last_question_timings",
            "last_question_timing_request",
            "last_question_timing_scope_key",
            "answer_notice",
            "agent_mermaid_cache",
            "mermaid_preview_cache",
        ):
            st.session_state.pop(key, None)
        if RAG_API_URL:
            submitted_scope = (
                "none"
                if agent_mode and selection == NO_REPOSITORY_SCOPE
                else selected.identity
                if selected is not None
                else "all"
            )
            scope_label = current_scope_label
            try:
                api_job = rag_api_client().start_answer(
                    question=question,
                    repository_scope=submitted_scope,
                    model=answer_model,
                    method=search_method,
                )
            except APIClientError as exc:
                st.session_state["latest_answer_attempt"] = "failed"
                st.session_state["last_search_failure"] = str(exc)
                st.session_state["last_search_failure_scope"] = scope_label
                st.session_state["last_search_failure_scope_key"] = (
                    current_scope_key if agent_mode else None
                )
                st.session_state["last_search_failure_request"] = (
                    scope_label,
                    search_method,
                    answer_model,
                    question,
                )
                record_chat_turn(
                    {
                        "scope": scope_label,
                        "scope_key": current_scope_key,
                        "question": question,
                        "method": search_method,
                        "model": answer_model,
                        "generations": loaded_generations,
                    },
                    "failed",
                    error=str(exc),
                )
                st.rerun()
            progress = api_job.get("progress", {})
            pinned_generations = progress.get("generations") if isinstance(progress, dict) else None
            if (
                not isinstance(pinned_generations, list)
                or not pinned_generations
                or any(
                    not isinstance(generation, (list, tuple))
                    or len(generation) != 2
                    or not all(isinstance(item, str) for item in generation)
                    for generation in pinned_generations
                )
            ):
                pinned_generations = loaded_generations
            st.session_state["answer_job"] = {
                "api": True,
                "job_id": api_job["id"],
                "scope": scope_label,
                "scope_key": current_scope_key,
                "generations": (
                    []
                    if agent_mode and selection == NO_REPOSITORY_SCOPE
                    else [tuple(generation) for generation in pinned_generations]
                ),
                "method": search_method,
                "model": answer_model,
                "question": question,
                "cancelled": False,
            }
            st.session_state["latest_answer_attempt"] = "running"
            st.rerun()

    if job:
        if job.get("api"):
            try:
                api_job = rag_api_client().job(job["job_id"])
            except APIClientError as exc:
                if exc.code in {"unknown_job", "result_expired"}:
                    st.session_state["answer_notice"] = (
                        "The active answer job expired or is no longer known. "
                        "The previous answer was not replaced."
                    )
                    record_chat_turn(job, "failed", error=str(exc))
                    st.session_state.pop("answer_job", None)
                    st.rerun()
                st.session_state["answer_notice"] = (
                    f"Could not refresh answer status: {exc}. "
                    "The API job is unchanged; retrying status refresh."
                )
                st.info(st.session_state["answer_notice"])
                return
            state = api_job["state"]
            if state not in {"running", "cancelling"} and (
                job.get("scope_invalidated")
                or job.get("discarded")
                and not job.get("stop_requested")
            ):
                st.session_state["answer_notice"] = (
                    "The answer was discarded because the repository scope or index changed."
                )
                record_chat_turn(job, "cancelled", api_job, error=st.session_state["answer_notice"])
                st.session_state.pop("answer_job")
                st.rerun()
            if state in {"running", "cancelling"}:
                st.caption(
                    "Stopping can take time. Cancellation requests a local stop; "
                    "backend termination is unconfirmed."
                )
                if state == "cancelling":
                    job["cancelled"] = True
                    st.info(
                        "Cancellation requested. Backend termination is unconfirmed "
                        "while the API worker exits."
                    )
                progress = api_job.get("progress", {})
                startup_error = progress.get("startup_error")
                if isinstance(startup_error, str):
                    startup_changed = not job.get("startup_failed")
                    job["startup_failed"] = True
                    st.session_state["latest_answer_attempt"] = "failed"
                    st.session_state["last_search_failure"] = startup_error
                    st.session_state["last_search_failure_scope"] = job["scope"]
                    st.session_state["last_search_failure_scope_key"] = (
                        job_scope_key if job["method"] == "Agent" else None
                    )
                    st.session_state["last_search_failure_request"] = (
                        job["scope"],
                        job["method"],
                        job["model"],
                        job["question"],
                    )
                    st.text(startup_error)
                    if startup_changed:
                        st.rerun()
                phase = progress.get("phase", "Preparing")
                elapsed = progress.get("elapsed", 0)
                if phase == "Loading model":
                    phase_elapsed = progress.get("phase_elapsed", elapsed)
                    st.status(f"Loading model · {phase_elapsed:.1f}s", state="running")
                else:
                    st.info(f"Answering question · {phase} · {elapsed:.1f}s")
                details = progress.get("details")
                if (
                    isinstance(details, dict)
                    and details
                    and not (
                        job.get("scope_invalidated")
                        or job.get("discarded")
                        and not job.get("stop_requested")
                    )
                ):
                    if job["method"] == "Agent":
                        show_agent_output(
                            details,
                            rag_api_client(),
                            partial=True,
                            key="agent_live",
                            repository_sources_available=(job_scope_key != NO_REPOSITORY_SCOPE),
                            scope_label=job["scope"],
                            budget=PreviewBudget(
                                max(
                                    0,
                                    MAX_CHAT_PREVIEW_BYTES
                                    - sum(
                                        len(image)
                                        for turn in st.session_state.get("chat_history", [])
                                        for name in ("preview_cache", "agent_preview_cache")
                                        for image in turn.get(name, {}).values()
                                        if isinstance(image, bytes)
                                    ),
                                )
                            ),
                        )
                    required_status_keys = {
                        "model_calls",
                        "rounds",
                        "stage",
                        "objective",
                        "required",
                        "gaps",
                        "distinctions",
                    }
                    if job["method"] == "Iterative" and required_status_keys.issubset(details):
                        st.text(iterative_status(details))
                        stop_stage = details.get("stop_stage")
                        if stop_stage and stop_stage != details["stage"]:
                            st.text(stop_stage)
                        show_iterative_details(details)
                return
            if state == "cancelled":
                record_api_timings(job, api_job)
                record_chat_turn(job, "cancelled", api_job)
                if job["method"] == "Agent":
                    st.session_state["last_failed_agent_output_details"] = api_job.get(
                        "progress", {}
                    ).get("details", {})
                    st.session_state["last_failed_agent_output_scope"] = job["scope"]
                    st.session_state["last_failed_agent_output_scope_key"] = job_scope_key
                st.session_state["latest_answer_attempt"] = "cancelled"
                st.session_state["answer_notice"] = (
                    "Cancellation requested; backend termination is unconfirmed."
                )
                st.session_state.pop("answer_job")
                st.rerun()
            if state == "failure":
                record_api_timings(job, api_job)
                error = api_job.get("error", {})
                if job["method"] == "Agent":
                    failed_details = api_job.get("progress", {}).get("details")
                    if isinstance(failed_details, dict):
                        st.session_state["last_failed_agent_details"] = failed_details
                if job["method"] == "Agent":
                    st.session_state["last_failed_agent_output_details"] = api_job.get(
                        "progress", {}
                    ).get("details", {})
                    st.session_state["last_failed_agent_output_scope"] = job["scope"]
                    st.session_state["last_failed_agent_output_scope_key"] = job_scope_key
                if job["method"] == "Iterative":
                    details = api_job.get("progress", {}).get("details")
                    if isinstance(details, dict):
                        failed_details = dict(details)
                        failed_details["candidate_assessments"] = []
                        failed_details["stage"] = (
                            f"Request failed; last stage: {details.get('stage', 'Unknown')}"
                        )
                        st.session_state["last_failed_iterative_details"] = failed_details
                st.session_state["latest_answer_attempt"] = "failed"
                st.session_state["last_search_failure"] = error.get(
                    "message",
                    "The RAG API could not answer the question.",
                )
                st.session_state["last_search_failure_scope"] = job["scope"]
                st.session_state["last_search_failure_scope_key"] = (
                    job_scope_key if job["method"] == "Agent" else None
                )
                st.session_state["last_search_failure_request"] = (
                    job["scope"],
                    job["method"],
                    job["model"],
                    job["question"],
                )
                record_chat_turn(
                    job, "failed", api_job, error=st.session_state["last_search_failure"]
                )
                st.session_state.pop("answer_job")
                st.rerun()
            if state == "success" and job.get("stop_requested"):
                record_api_timings(job, api_job)
                record_chat_turn(job, "cancelled", api_job)
                if job["method"] == "Agent":
                    st.session_state["last_failed_agent_output_details"] = api_job.get(
                        "progress", {}
                    ).get("details", {})
                    st.session_state["last_failed_agent_output_scope"] = job["scope"]
                    st.session_state["last_failed_agent_output_scope_key"] = job_scope_key
                st.session_state["latest_answer_attempt"] = "cancelled"
                st.session_state["answer_notice"] = (
                    "Cancellation requested; the late API result was discarded."
                )
                st.session_state.pop("answer_job")
                st.rerun()
            if job.get("discarded") and not job.get("stop_requested"):
                st.session_state["answer_notice"] = (
                    "The answer was discarded because the repository scope or index changed."
                )
                record_chat_turn(job, "cancelled", api_job, error=st.session_state["answer_notice"])
                st.session_state.pop("answer_job")
                st.rerun()
            result = api_job["result"]
            sources = []
            for source in result["sources"]:
                sources.append(
                    SimpleNamespace(
                        repository=source["repository"],
                        identity=source["repository_id"],
                        chunk=SimpleNamespace(
                            path=source["path"],
                            start_line=source["start_line"],
                            end_line=source["end_line"],
                            text=source["excerpt"],
                        ),
                    )
                )
            st.session_state["last_answer"] = (
                job["scope"],
                job["method"],
                job["model"],
                job["question"],
                result["answer"],
                sources,
            )
            st.session_state["last_answer_generations"] = list(job["generations"])
            st.session_state["last_answer_scope_key"] = job_scope_key
            record_api_timings(job, api_job)
            st.session_state["latest_answer_attempt"] = "completed"
            if job["method"] == "Iterative":
                st.session_state["last_iterative_details"] = result["details"]
                st.session_state["last_iterative_evidence"] = result["evidence_numbers"]
                st.session_state["last_iterative_incomplete_lines"] = result[
                    "incomplete_source_numbers"
                ]
            if job["method"] == "Agent":
                st.session_state["last_agent_details"] = result["details"]
            if job["method"] == "Agent":
                st.session_state["last_agent_output_details"] = result["details"]
            record_chat_turn(job, "answered", api_job)
            st.session_state.pop("answer_job")
            st.rerun()
    elif "answer_notice" in st.session_state:
        st.info(st.session_state["answer_notice"])


if "last_failed_iterative_details" in st.session_state and not st.session_state.get("chat_history"):
    failed_details = st.session_state["last_failed_iterative_details"]
    st.text(iterative_status(failed_details))
    stop_stage = failed_details.get("stop_stage")
    if stop_stage and stop_stage not in failed_details["stage"]:
        st.text(stop_stage)
    st.caption(
        "Iterative search does not switch methods. If planning timed out or returned invalid "
        "or inconsistent output, retry or choose another installed model."
    )
    show_iterative_details(failed_details)

failed_request = st.session_state.get("last_search_failure_request")
failed_request_is_general = (
    isinstance(failed_request, tuple) and len(failed_request) >= 2 and failed_request[1] == "Agent"
)
failed_scope_key = st.session_state.get("last_search_failure_scope_key")
if failed_scope_key is None:
    failed_scope_key = st.session_state.get("last_failed_agent_output_scope_key")
failed_scope_unknown = failed_scope_key is None and (
    "last_failed_agent_output_details" in st.session_state or failed_request_is_general
)
if "last_failed_agent_output_details" in st.session_state and not st.session_state.get(
    "chat_history"
):
    failed_scope = st.session_state.get("last_failed_agent_output_scope", UNKNOWN_REPOSITORY_SCOPE)
    if failed_scope_unknown:
        st.warning("The partial output's repository scope could not be confirmed.")
    elif isinstance(failed_scope, str):
        failed_scope = agent_scope_display(failed_scope, failed_scope_key)
    show_agent_output(
        st.session_state["last_failed_agent_output_details"],
        rag_api_client(),
        partial=True,
        key="agent_failed",
        state=st.session_state.get("latest_answer_attempt", "failed"),
        repository_sources_available=failed_scope_key not in (None, NO_REPOSITORY_SCOPE),
        scope_label=failed_scope,
        scope_unknown=failed_scope_unknown,
    )

active_answer = st.session_state.get("answer_job") is not None
if (
    "last_question_timings" in st.session_state
    and not active_answer
    and not st.session_state.get("chat_history")
):
    if not st.session_state.get("chat_history") and (
        "last_search_failure" not in st.session_state
        or st.session_state.get("latest_answer_attempt") == "cancelled"
    ):
        timing_label = (
            "Stopped request timing: "
            if st.session_state.get("latest_answer_attempt") == "cancelled"
            else "Latest completed request timing: "
        )
        st.caption(timing_label + timing_summary(st.session_state["last_question_timings"]))
    if "last_question_timing_request" in st.session_state:
        timing_scope, timing_method, timing_model, timing_question = st.session_state[
            "last_question_timing_request"
        ]
        if timing_method == "Agent":
            timing_scope = agent_scope_display(
                timing_scope,
                st.session_state.get("last_question_timing_scope_key"),
            )
        st.text(
            f"Timed request: {escape_display_text(timing_model)} · {timing_method} · "
            f"{timing_scope} · {escape_display_text(timing_question)}"
        )

if (
    "last_search_failure" in st.session_state
    and "last_question_timings" in st.session_state
    and not index_is_stale
    and not active_answer
    and st.session_state.get("latest_answer_attempt") != "cancelled"
    and not st.session_state.get("chat_history")
):
    st.caption(
        "Failed request timing: " + timing_summary(st.session_state["last_question_timings"])
    )

if (
    "last_search_failure" in st.session_state
    and "last_search_failure_scope" in st.session_state
    and not st.session_state.get("chat_history")
):
    failure_scope = st.session_state["last_search_failure_scope"]
    if failed_request_is_general:
        failure_scope = agent_scope_display(failure_scope, failed_scope_key)
    else:
        failure_scope = escape_display_text(failure_scope)
    st.caption(f"Failed request scope: {escape_markdown_text(failure_scope)}")

if (
    "last_search_failure" in st.session_state
    and "last_search_failure_request" in st.session_state
    and not st.session_state.get("chat_history")
):
    scope, method, model, failed_question = st.session_state["last_search_failure_request"]
    if method == "Agent":
        scope = agent_scope_display(scope, failed_scope_key)
    else:
        scope = escape_display_text(scope)
    st.text(
        f"Failed request: {escape_display_text(model)} · {method} · {scope} · "
        f"{escape_display_text(failed_question)}"
    )

if (
    "last_search_failure" in st.session_state
    and "last_answer" not in st.session_state
    and not st.session_state.get("chat_history")
):
    st.error("Could not answer the question.")
    st.text(st.session_state["last_search_failure"])
    if st.button("Dismiss error", disabled=active_answer):
        for key in (
            "last_search_failure",
            "last_search_failure_scope",
            "last_search_failure_scope_key",
            "last_search_failure_request",
            "last_failed_iterative_details",
            "last_failed_agent_details",
            "last_failed_agent_output_details",
            "last_failed_agent_output_scope",
            "last_failed_agent_output_scope_key",
            "last_agent_output_details",
            "last_agent_details",
            "last_question_timings",
            "last_question_timing_request",
            "last_question_timing_scope_key",
        ):
            st.session_state.pop(key, None)
        st.rerun()


def render_answer_card(
    display: dict,
    *,
    turn_key: str = "",
    latest: bool = True,
    preview_cache: dict | None = None,
    agent_cache: dict | None = None,
    budget: PreviewBudget | None = None,
):
    (
        answer_scope,
        answer_method,
        answer_model,
        answered_question,
        answer,
        sources,
    ) = display["last_answer"]
    answer_generations = display.get("last_answer_generations")
    answer_scope_key = display.get("last_answer_scope_key")
    answer_scope_unknown = answer_method == "Agent" and answer_scope_key is None
    answer_is_repository_grounded = answer_method != "Agent" or (
        answer_scope_key != NO_REPOSITORY_SCOPE
        if answer_scope_key is not None
        else bool(answer_generations or sources)
    )
    if answer_scope_unknown:
        answer_scope = UNKNOWN_REPOSITORY_SCOPE
    elif answer_method == "Agent":
        answer_scope = agent_scope_display(answer_scope, answer_scope_key)
    if answer_scope_key is not None and answer_scope_key != current_scope_key:
        st.warning("The repository scope changed since this answer was requested.")
    if answer_scope_unknown:
        st.warning(
            "This previous answer's repository scope is unknown, and its index freshness "
            "could not be confirmed."
        )
    elif answer_is_repository_grounded and not answer_generations:
        st.warning("This previous answer's index freshness could not be confirmed.")
    elif (
        answer_generations
        and answer_is_repository_grounded
        and RAG_API_URL
        and (repository_status_skipped or repository_status_error)
    ):
        st.warning(
            "This answer's index freshness could not be confirmed because repository status "
            "was not refreshed."
        )
    elif isinstance(answer_generations, list):
        if RAG_API_URL:
            current_indexes = {
                item["id"]: item for item in repository_status.get("repositories", [])
            }
            pinned_repository_ids = {
                repository_id for repository_id, _generation in answer_generations
            }
            answer_uses_old_index = (
                (
                    answer_scope_key is not None
                    and answer_scope_key[0] == "all"
                    or answer_scope_key is None
                    and len(pinned_repository_ids) > 1
                )
                and set(current_indexes) != pinned_repository_ids
            ) or any(
                repository_id not in current_indexes
                or not current_indexes[repository_id]["available"]
                or current_indexes[repository_id]["index"]["state"] != "ready"
                or current_indexes[repository_id]["index"].get("generation") != generation
                for repository_id, generation in answer_generations
            )
        else:
            answer_uses_old_index = (
                answer_scope_key is not None
                and answer_scope_key == current_scope_key
                and (index_is_stale or loaded_generations != answer_generations)
            )
        if answer_uses_old_index:
            st.warning(
                f"This answer for {escape_markdown_text(answer_scope)} used an earlier "
                "index or repository scope. "
                "Check status and build/refresh missing or stale indexes before asking again."
            )
    if answer_method == "Iterative" and "last_iterative_details" in display:
        details = display["last_iterative_details"]
        st.text(iterative_status(details))
        show_iterative_details(details)
    if answer_method == "Agent" and "last_agent_output_details" in display:
        show_agent_output(
            display["last_agent_output_details"],
            api,
            partial=False,
            key=f"{turn_key}agent_done",
            repository_sources_available=answer_is_repository_grounded,
            scope_label=answer_scope,
            scope_unknown=answer_scope_unknown,
            cache=agent_cache,
            budget=budget,
        )
    if latest and active_answer and st.session_state["answer_job"].get("startup_failed"):
        st.warning("Previous answer; the latest request failed to start. Cleanup is in progress.")
        st.text(st.session_state["last_search_failure"])
    elif latest and active_answer:
        st.warning("Previous answer; a new request is in progress.")
    elif latest and st.session_state.get("latest_answer_attempt") == "cancelled":
        st.warning("Previous answer; the latest request was stopped.")
    elif latest and "last_search_failure" in st.session_state:
        st.warning("Previous answer; the latest request failed.")
        st.text(st.session_state["last_search_failure"])
    if answer_method == "Agent" and not answer_is_repository_grounded:
        answer_text, uncited = answer, False
    else:
        answer_text, uncited = separate_citation_warning(answer)
    generated_diagrams = (
        extract_mermaid_blocks(answer_text, maximum=MAX_DIAGRAM_PREVIEWS + 1)
        if answer_method == "Agent"
        else []
    )
    answer_previews = [
        DiagramPreview(f"generated diagram {number} (unverified)", diagram)
        for number, diagram in enumerate(generated_diagrams[:MAX_DIAGRAM_PREVIEWS], 1)
    ]
    source_previews = []
    diagram_previews = list(answer_previews)
    for number, source in enumerate(sources, 1):
        chunk = source.chunk
        source_repository = source.repository
        if answer_method == "Agent":
            if (
                answer_scope_key is not None
                and answer_scope_key[0] == "repositories"
                and source.identity in answer_scope_key[1]
            ):
                source_repository = escape_markdown_text(answer_scope)
            elif isinstance(source.identity, str) and source.identity:
                source_repository = agent_repository_markdown_display(
                    source.identity,
                    source_repository,
                )
            else:
                source_repository = (
                    escape_markdown_text(source_repository) + " · repository ID unavailable"
                )
        else:
            source_repository = escape_markdown_text(source_repository)
        label = (
            f"[{number}] {source_repository} · {escape_markdown_text(chunk.path)} · "
            f"lines {chunk.start_line}-{chunk.end_line}"
        )
        remaining = MAX_DIAGRAM_PREVIEWS - len(diagram_previews)
        diagrams = extract_mermaid_blocks(chunk.text, maximum=remaining + 1)
        previews = [DiagramPreview(label, diagram) for diagram in diagrams[:remaining]]
        source_previews.append((label, previews, bool(diagrams), len(diagrams) > len(previews)))
        diagram_previews.extend(previews)
    active_diagrams = {diagram.code for diagram in diagram_previews}
    with st.container(border=True, key=f"{turn_key}answer_card"):
        evidence_numbers = display.get("last_iterative_evidence", [])
        heading = (
            "Evidence status"
            if answer_method == "Iterative"
            and answer_text in ("Insufficient evidence", "No relevant source material was found.")
            else "Answer"
        )
        st.subheader(heading, icon=":material/auto_awesome:")
        with st.container(key=f"{turn_key}answer_metadata"):
            st.text(f"{answer_model} · {answer_method} · {answer_scope}", width="stretch")
        st.html(ANSWER_MARKDOWN.render(answer_text))
        if answer_method not in {"Agent", "Iterative"}:
            st.caption(
                "Model output and citations are unverified; inspect the retrieved source excerpts."
            )
        if answer_method == "Agent":
            st.caption(
                "Model-generated and unverified; repository scope could not be confirmed."
                if answer_scope_unknown
                else "Model-generated, unverified, and not repository-grounded."
                if not answer_is_repository_grounded
                else "Model-generated, unverified; inspect the selected repository sources."
            )
        if answer_previews:
            st.caption(
                "Model-generated diagrams are unverified. Inspect the Mermaid source. "
                if answer_method == "Agent"
                else "Model-generated diagrams are unverified. Inspect the Mermaid "
                "source and retrieved evidence. Previews follow the order of the "
                "answer's Mermaid blocks."
            )
            render_mermaid_previews(
                api,
                answer_previews,
                active_sources=active_diagrams,
                cache=preview_cache,
                retry_key=f"{turn_key}retry_generated_mermaid_previews",
                repository_sources_available=answer_is_repository_grounded,
                budget=budget,
            )
            if len(generated_diagrams) > len(answer_previews):
                st.caption("Additional generated diagrams are not previewed.")
        if answer_method == "Iterative" and heading == "Answer":
            st.caption(
                "Model-generated explanation; its relevance and support are not verified. "
                "Inspect the sources."
            )
            if evidence_numbers:
                st.text("Model-selected sources: " + " ".join(f"[{n}]" for n in evidence_numbers))
        if uncited:
            if answer_method == "Iterative" and heading == "Evidence status":
                st.warning(
                    "Unverified model assessment: inspect the retrieved sources or try again.",
                    icon=":material/warning:",
                )
            else:
                st.warning(NO_CITATION_WARNING, icon=":material/warning:")
        if answer_method == "Iterative" and evidence_numbers:
            incomplete_numbers = display.get("last_iterative_incomplete_lines", [])
            if any(number in incomplete_numbers for number in evidence_numbers):
                st.caption("Some source lines may be incomplete; inspect the evidence.")
            for evidence_number in evidence_numbers:
                source = sources[evidence_number - 1]
                chunk = source.chunk
                evidence_label = "Selected source excerpt"
                label = (
                    f"{evidence_label} [{evidence_number}] · "
                    f"{escape_markdown_text(source.repository)} · "
                    f"{escape_markdown_text(chunk.path)} · "
                    f"lines {chunk.start_line}-{chunk.end_line}"
                )
                with st.expander(label, expanded=False):
                    if evidence_number in incomplete_numbers:
                        st.warning("Some excerpt lines may be incomplete.")
                    st.caption("Inspect the original file for wider context.")
                    st.code(chunk.text, language=None, wrap_lines=True)
    if answer_method == "Agent" and not answer_is_repository_grounded:
        st.caption(
            "Retrieved sources are unavailable; repository scope could not be confirmed."
            if answer_scope_unknown
            else "None — Agent mode did not search or inspect a repository."
        )
    else:
        st.subheader("Retrieved sources", icon=":material/description:")
    if diagram_previews:
        st.caption(
            "At most three complete Mermaid fences in the answer and sources are previewed "
            "as PNGs by the local RAG API. Additional diagrams remain as text. "
            "Blocks split across chunks are not previewed."
        )
    for number, (source, (label, previews, has_diagram, limit_reached)) in enumerate(
        zip(sources, source_previews), 1
    ):
        source_label = label
        if has_diagram:
            source_label += " · Mermaid diagram"
            if limit_reached:
                source_label += " (preview limit reached)"
        with st.expander(source_label, icon=":material/description:"):
            if answer_method == "Iterative" and number in display.get(
                "last_iterative_incomplete_lines", []
            ):
                st.warning("Some excerpt lines may be incomplete.")
            st.code(source.chunk.text, language=None, wrap_lines=True)
            if previews:
                render_mermaid_previews(
                    api,
                    previews,
                    active_sources=active_diagrams,
                    cache=preview_cache,
                    retry_key=f"{turn_key}retry_mermaid_previews_{number}",
                    budget=budget,
                )


history = st.session_state.setdefault("chat_history", [])
displayed_turns = list(history)
if "last_answer" in st.session_state and not displayed_turns:
    captured = {
        key: st.session_state[key] for key in ANSWER_DISPLAY_KEYS if key in st.session_state
    }
    saved_scope, saved_method, saved_model, saved_question, _, _ = captured["last_answer"]
    displayed_turns.insert(
        0,
        {
            "id": 0,
            "question": saved_question,
            "method": saved_method,
            "model": saved_model,
            "scope": saved_scope,
            "scope_key": captured.get("last_answer_scope_key"),
            "outcome": "answered",
            "display": captured,
            "timings": captured.get("last_question_timings", {}),
        },
    )
latest_success = next(
    (turn["id"] for turn in reversed(displayed_turns) if turn["outcome"] == "answered"), None
)
omitted_turns = st.session_state.get("chat_sequence", 0) - len(history)
with st.container(key="chat_header"):
    chat_title_column, save_chat_column, new_chat_column = st.columns(
        [1, 0.45, 0.13], gap="small", vertical_alignment="center"
    )
    with chat_title_column:
        st.title("Chat", icon=":material/chat:")
        if displayed_turns:
            st.caption(
                "Prior turns stay out of model context."
                if st.session_state.get("saved_chat_id") and not _has_legacy_answer()
                else "Session-only; prior turns stay out of model context."
            )
    with save_chat_column:
        has_legacy_answer = _has_legacy_answer()
        saved_chat = bool(st.session_state.get("saved_chat_id")) and not has_legacy_answer
        save_retry = (
            bool(st.session_state.get("saved_chat_update_failed")) and not has_legacy_answer
        )
        st.button(
            "Retry save" if save_retry else "Saved locally" if saved_chat else "Save chat",
            key="save_chat",
            icon=":material/save:" if save_retry or not saved_chat else ":material/check:",
            on_click=save_active_chat,
            disabled=(saved_chat and not save_retry)
            or not displayed_turns
            or active_answer
            or index_operation_active,
            help=(
                "Retry updating this locally saved transcript."
                if save_retry
                else "This conversation is saved on this device."
                if saved_chat
                else "Save this transcript locally. Saved turns are not sent as model context."
            ),
            width="stretch",
        )
    with new_chat_column:
        st.button(
            "New chat",
            key="new_chat",
            icon=":material/add:",
            on_click=clear_chat,
            disabled=bool(
                active_answer
                or index_operation_active
                or (
                    _has_unsaved_chat()
                    and not st.session_state.get("confirm_discard_unsaved_chat", False)
                )
            ),
            help=(
                "Save this chat or confirm discarding it in Chat history."
                if _has_unsaved_chat()
                else "Clear this transcript; saved conversations, repositories, indexes and "
                "models remain available."
            ),
            width="stretch",
        )
with st.container(key="mobile_history_hint"):
    st.caption("Open the top-left sidebar to browse saved chats.")
if omitted_turns > 0:
    st.caption(
        f"Showing the latest {MAX_CHAT_TURNS} turns; {omitted_turns} earlier turns were removed."
    )
preview_budget = PreviewBudget(
    max(
        0,
        MAX_CHAT_PREVIEW_BYTES
        - sum(
            len(image)
            for name in ("agent_mermaid_cache", "mermaid_preview_cache")
            for image in st.session_state.get(name, {}).values()
            if isinstance(image, bytes)
        ),
    )
)
for turn in displayed_turns:
    turn_key = f"chat_{turn['id']}_"
    with st.chat_message("user"):
        st.text(escape_display_text(turn["question"]))
    with st.chat_message("assistant"):
        if turn["outcome"] == "answered":
            render_answer_card(
                turn["display"],
                turn_key=turn_key,
                latest=turn["id"] == latest_success,
                preview_cache=turn.setdefault("preview_cache", {}),
                agent_cache=turn.setdefault("agent_preview_cache", {}),
                budget=preview_budget,
            )
        else:
            scope_label = (
                agent_scope_display(turn["scope"], turn["scope_key"])
                if turn["method"] == "Agent"
                else escape_display_text(turn["scope"])
            )
            st.text(f"{turn['model']} · {turn['method']} · {scope_label}")
            st.warning(
                "Request discarded because its scope or index changed."
                if turn.get("discarded")
                else "Request cancelled; retained output is partial."
                if turn["outcome"] == "cancelled"
                else "Request failed; retained output is partial."
            )
            if turn.get("error"):
                if turn["outcome"] == "failed":
                    st.error("Could not answer the question.")
                st.text(turn["error"])
                st.caption(f"Failed request scope: {escape_markdown_text(scope_label)}")
                st.text(
                    f"Failed request: {escape_display_text(turn['model'])} · {turn['method']} · "
                    f"{scope_label} · {escape_display_text(turn['question'])}"
                )
            if turn["method"] == "Agent" and not turn.get("discarded"):
                show_agent_output(
                    turn["details"],
                    api,
                    partial=True,
                    key=f"{turn_key}partial",
                    state=turn["outcome"],
                    repository_sources_available=turn["scope_key"]
                    not in (None, NO_REPOSITORY_SCOPE),
                    scope_label=scope_label,
                    scope_unknown=turn["scope_key"] is None,
                    cache=turn.setdefault("agent_preview_cache", {}),
                    budget=preview_budget,
                )
            elif turn["method"] == "Iterative" and turn["details"]:
                failed_details = dict(turn["details"])
                failed_details["candidate_assessments"] = []
                failed_details["stage"] = (
                    f"Request {turn['outcome']}; last stage: "
                    f"{failed_details.get('stage', 'unknown')}"
                )
                st.text(iterative_status(failed_details))
                stop_stage = failed_details.get("stop_stage")
                if stop_stage and stop_stage not in failed_details["stage"]:
                    st.text(stop_stage)
                st.caption(
                    "Iterative search does not switch methods. If planning timed out or returned "
                    "invalid or inconsistent output, retry or choose another installed model."
                )
                show_iterative_details(failed_details)
        if turn["timings"]:
            timing_scope = (
                agent_scope_display(turn["scope"], turn["scope_key"])
                if turn["method"] == "Agent"
                else escape_display_text(turn["scope"])
            )
            st.caption(
                (
                    "Latest completed request timing: "
                    if turn["id"] == latest_success and turn["outcome"] == "answered"
                    else "Completed request timing: "
                    if turn["outcome"] == "answered"
                    else "Stopped request timing: "
                    if turn["outcome"] == "cancelled"
                    else "Failed request timing: "
                )
                + timing_summary(turn["timings"])
            )
            st.text(
                f"Timed request: {escape_display_text(turn['model'])} · {turn['method']} · "
                f"{timing_scope} · {escape_display_text(turn['question'])}"
            )

st.markdown(
    "<style>.st-key-chat_composer {max-height:45dvh;overflow-y:auto;"
    "padding:0.75rem !important;gap:0.5rem !important;}</style>",
    unsafe_allow_html=True,
)
if st.session_state.get("answer_job"):
    with st.chat_message("user"):
        st.text(escape_display_text(st.session_state["answer_job"]["question"]))
    with st.chat_message("assistant"):
        question_panel()
else:
    question_panel()

st.markdown(
    """
    <style>
    :root {
        color-scheme: dark;
        --console-canvas: #0b1220;
        --console-sidebar: #111b2b;
        --console-surface: #141f30;
        --console-surface-raised: #19273a;
        --console-border: #2a3a4f;
        --console-text: #e5edf7;
        --console-muted: #9aabc0;
        --console-accent: #20c8b5;
        --console-accent-strong: #44deca;
        --console-focus: #79e4d7;
    }

    html, body, [data-testid="stAppViewContainer"],
    [data-testid="stMain"], [data-testid="stMainBlockContainer"] {
        background: var(--console-canvas) !important;
        color: var(--console-text);
    }
    [data-testid="stSidebar"], [data-testid="stSidebar"] > div:first-child,
    [data-testid="stSidebarContent"] {
        background: var(--console-sidebar) !important;
    }
    [data-testid="stHeader"], [data-testid="stSidebarHeader"] {
        background: #0e1827 !important;
        border-color: var(--console-border) !important;
    }
    [data-testid="stMainBlockContainer"] {
        padding-top: 1.25rem !important;
        padding-bottom: 1.25rem !important;
    }
    .repository-app-brand {
        color: var(--console-text) !important;
        letter-spacing: .01em;
    }
    .repository-app-brand-icon {
        color: var(--console-accent) !important;
    }
    main h1 {
        color: var(--console-text);
        font-size: clamp(1.1rem, 1.8vw, 1.35rem) !important;
        letter-spacing: -.035em;
        margin-bottom: .2rem !important;
    }
    main h2, main h3 {
        color: var(--console-text);
        letter-spacing: -.015em;
    }
    [data-testid="stCaptionContainer"] {
        color: var(--console-muted);
    }
    [data-testid="stChatMessage"] {
        max-width: 900px;
        margin-inline: auto;
        padding-inline: .25rem;
    }
    [data-testid="stChatMessageAvatarUser"],
    [data-testid="stChatMessageAvatarAssistant"] {
        color: #06231f !important;
        background: linear-gradient(145deg, #20c8b5, #148d86) !important;
        border-radius: 50% !important;
    }
    [data-testid="stChatMessageAvatarUser"] > span,
    [data-testid="stChatMessageAvatarAssistant"] > span {
        background: transparent !important;
    }
    [data-testid="stChatMessageAvatarUser"] [data-testid="stIconMaterial"],
    [data-testid="stChatMessageAvatarAssistant"] [data-testid="stIconMaterial"] {
        color: #06231f !important;
    }
    [data-testid="stChatMessageContent"][aria-label="Chat message from user"] {
        background: var(--console-surface-raised);
        border: 1px solid var(--console-border);
        border-radius: 14px;
        padding: .65rem .9rem;
    }
    [data-testid="stChatMessageContent"][aria-label="Chat message from assistant"] {
        background: transparent;
        border: 0;
        padding: .25rem 0;
    }
    [data-testid="stLayoutWrapper"]:has(.st-key-chat_header) {
        position: sticky;
        top: 60px;
        z-index: 999989;
    }
    .st-key-chat_header {
        max-width: 900px;
        margin: 0 auto .55rem;
        padding: .35rem .45rem .55rem;
        background: var(--console-canvas);
        border-bottom: 1px solid var(--console-border);
    }
    .st-key-chat_header [data-testid="stHorizontalBlock"] {
        align-items: center;
        flex-wrap: nowrap;
    }
    .st-key-chat_header [data-testid="stColumn"]:first-child {
        flex: 1 1 auto !important;
        width: auto !important;
        min-width: 0;
    }
    .st-key-chat_header [data-testid="stColumn"]:nth-child(2) {
        flex: 0 1 148px !important;
        width: 148px !important;
        min-width: 0 !important;
    }
    .st-key-chat_header [data-testid="stColumn"]:last-child {
        flex: 0 0 44px !important;
        width: 44px !important;
        min-width: 44px !important;
    }
    .st-key-chat_header h1 {
        margin: 0 !important;
        font-size: 1rem !important;
        line-height: 1.4;
    }
    .st-key-chat_header [data-testid="stCaptionContainer"] {
        font-size: .75rem;
        line-height: 1.35;
        margin-top: .1rem;
    }
    .st-key-answer_card {
        background: var(--console-surface) !important;
        border: 1px solid var(--console-border) !important;
        border-radius: 14px !important;
    }
    .st-key-answer_metadata [data-testid="stText"] {
        color: var(--console-muted) !important;
        font-size: .82rem !important;
    }
    .st-key-answered_question {
        background: #142b3a !important;
        border-left-color: var(--console-accent) !important;
    }
    [data-testid="stExpander"] {
        border-color: var(--console-border);
        border-radius: 10px;
    }
    [data-testid="stTextArea"] textarea,
    [data-testid="stTextInput"] input,
    [data-testid="stSelectbox"] [data-baseweb="select"] > div {
        background: #101a29 !important;
        border-color: var(--console-border) !important;
        color: var(--console-text) !important;
    }
    [data-testid="stTextArea"] textarea::placeholder {
        color: #8497ad !important;
        opacity: 1;
    }
    [data-testid="stTextArea"] textarea:focus,
    [data-testid="stTextInput"] input:focus,
    [data-testid="stSelectbox"] [data-baseweb="select"]:focus-within {
        border-color: var(--console-accent) !important;
        box-shadow: 0 0 0 1px var(--console-accent) !important;
    }
    [data-testid="stButton"] button:focus-visible,
    [data-testid="stSelectbox"] button:focus-visible,
    [data-testid="stExpander"] summary:focus-visible {
        outline: 2px solid var(--console-focus) !important;
        outline-offset: 2px !important;
    }
    .st-key-chat_composer {
        max-width: 860px;
        max-height: 45dvh;
        margin-inline: auto;
        overflow-y: auto;
        padding: .55rem !important;
        gap: .3rem !important;
        background: rgba(20, 31, 48, .97);
        border: 1px solid #35475c;
        border-radius: 16px;
        box-shadow: 0 10px 36px rgba(0, 0, 0, .28);
        backdrop-filter: blur(14px);
    }
    [data-testid="stBottom"] {
        background: linear-gradient(180deg, transparent, rgba(11, 18, 32, .96) 22%) !important;
        border-top: 1px solid rgba(42, 58, 79, .7);
    }
    .st-key-question_box [data-testid="stTextArea"] textarea {
        height: 56px !important;
        min-height: 56px !important;
        padding: .7rem .8rem !important;
        resize: vertical;
    }
    .st-key-question_box [data-testid="stTextAreaRootElement"] {
        border: 0 !important;
        background: transparent !important;
    }
    .st-key-question_submit button {
        min-width: 44px !important;
        min-height: 44px !important;
        border: 1px solid #2ad2bf !important;
        border-radius: 11px !important;
        background: #16a999 !important;
        color: #06231f !important;
        box-shadow: none !important;
    }
    .st-key-question_submit button:hover:not(:disabled) {
        background: #21c4b1 !important;
        border-color: var(--console-accent-strong) !important;
    }
    .st-key-question_submit button [data-testid="stIconMaterial"] {
        color: #06231f !important;
        font-size: 1.25rem !important;
    }
    .st-key-composer_footer {
        max-width: 30rem;
        gap: .25rem;
    }
    .st-key-composer_footer [data-testid="stSelectbox"] [data-baseweb="select"] > div,
    .st-key-composer_footer [data-testid="stButton"] button {
        min-height: 40px;
    }
    .st-key-composer_footer [data-testid="stButton"] button {
        border-color: var(--console-border);
        background: #18263a;
    }
    .st-key-new_chat button,
    .st-key-recheck_model button,
    .st-key-refresh_index button {
        border-color: #397c79;
        color: #83e2d6;
    }
    [data-testid="stStatusWidgetRunningIcon"] {
        display: none !important;
    }

    @media (max-width: 767px) {
        [data-testid="stMainBlockContainer"] {
            padding: .75rem .65rem 1rem !important;
        }
        .st-key-chat_header {
            width: 100%;
        }
        .st-key-chat_header [data-testid="stColumn"]:nth-child(2) {
            flex: 0 0 144px !important;
            width: 144px !important;
        }
        .st-key-chat_header [data-testid="stCaptionContainer"] {
            display: none !important;
        }
        .st-key-mobile_history_hint {
            margin-top: .9rem;
        }
        [data-testid="stChatMessage"] {
            max-width: 100%;
            padding-inline: 0;
        }
        .st-key-chat_composer {
            width: 100%;
            max-width: 100%;
            max-height: 45dvh;
            padding: .45rem !important;
            border-radius: 13px;
        }
        .st-key-question_box [data-testid="stTextArea"] textarea {
            height: 58px !important;
            min-height: 58px !important;
        }
    }
    @media (max-width: 520px) {
        .st-key-composer_footer {
            max-width: 100%;
        }
        .st-key-composer_footer [data-testid="stHorizontalBlock"] {
            flex-wrap: wrap;
            row-gap: .35rem;
        }
        .st-key-composer_footer [data-testid="stColumn"]:first-child,
        .st-key-composer_footer [data-testid="stColumn"]:last-child {
            width: 100% !important;
            flex: 1 1 100% !important;
        }
        .st-key-composer_footer [data-testid="stSelectbox"],
        .st-key-composer_footer [data-testid="stButton"] {
            width: 100%;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)
