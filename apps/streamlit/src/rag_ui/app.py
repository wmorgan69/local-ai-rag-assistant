"""Streamlit interface for the local repository assistant."""

import os
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

import httpx
import streamlit as st
from markdown_it import MarkdownIt

from rag_ui.api_client import APIClientError, RAGAPIClient
from rag_ui.mermaid import (
    MAX_DIAGRAM_PREVIEWS,
    DiagramPreview,
    extract_mermaid_blocks,
    render_mermaid_previews,
)

MAX_QUESTION_CHARS = 2_000
NO_CITATION_WARNING = "The model did not cite a source; verify this answer manually."


def normalize_model_name(model: str) -> str:
    return model.removesuffix(":latest")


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
    ".st-key-answer_card { background: #10223b; border-color: #1a527a; }"
    '.st-key-answer_metadata [data-testid="stText"] '
    "{ color: #a3b3cc; font-size: 0.875rem; }"
    ".st-key-answered_question { background: #103354; "
    "border-left: 4px solid #00c8ed; border-radius: 0.35rem; padding: 0.65rem 0.85rem; }"
    '.st-key-question_design [data-testid="InputInstructions"] '
    "{ position: absolute; left: 12px; right: auto; top: calc(100% + 6px); "
    "bottom: auto; margin: 0; }"
    '.st-key-question_design [data-testid="stElementContainer"]:has([data-testid="stTextArea"]) '
    "{ overflow: visible; }"
    "@media (max-width: 767px) {"
    '.st-key-question_design [data-testid="stTextArea"] { margin-bottom: 26px; }'
    '.st-key-question_design [data-testid="stHorizontalBlock"] '
    "{ flex-direction: column; }"
    '.st-key-question_design [data-testid="stHorizontalBlock"] [data-testid="stColumn"] '
    "{ width: 100% !important; flex: 1 1 100% !important; }"
    '.st-key-question_design [data-testid="stFormSubmitButton"] button '
    "{ width: 100%; min-height: 44px; }"
    '[data-testid="stHorizontalBlock"]:has(.st-key-load_model) { flex-direction: column; }'
    '[data-testid="stHorizontalBlock"]:has(.st-key-load_model) [data-testid="stColumn"] '
    "{ width: 100% !important; flex: 1 1 100% !important; }"
    ".st-key-load_model button { width: 100%; }"
    '.st-key-load_model button [data-testid="stMarkdownContainer"] '
    "{ position: static; width: auto; height: auto; margin: 0; overflow: visible; clip: auto; }"
    "}"
    "@media (min-width: 768px) {"
    '.st-key-question_design [data-testid="stForm"] '
    "{ border: 1px solid #008cff; border-radius: 0.5rem; "
    "background: #10223b; padding: 0.25rem; margin-bottom: 26px; }"
    '.st-key-question_design [data-testid="stForm"]:focus-within '
    "{ outline: 2px solid #69b8ff; outline-offset: 2px; }"
    '.st-key-question_design [data-testid="stTextAreaRootElement"] '
    "{ border: 0; background: transparent; }"
    '.st-key-question_design [data-testid="stTextArea"] textarea '
    "{ padding-right: 130px; }"
    '.st-key-question_design [data-testid="stHorizontalBlock"] '
    "{ position: relative; }"
    '.st-key-question_design [data-testid="stColumn"]:first-child '
    "{ flex: 1 1 100% !important; width: 100% !important; }"
    '.st-key-question_design [data-testid="stColumn"]:last-child '
    "{ position: absolute; right: 20px; top: 50%; transform: translateY(-50%); "
    "width: 100px !important; }"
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


def timing_summary(timings: dict[str, float]) -> str:
    return " | ".join(
        f"{label}: {timings[label]:.2f}s" if label in timings else f"{label}: not run"
        for label in ("Repository check", "Retrieval", "Model response", "Total")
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


def record_index_skips(state: dict, api_job: dict) -> None:
    progress = api_job.get("progress")
    skipped = progress.get("skipped") if isinstance(progress, dict) else None
    if isinstance(skipped, list):
        state["last_scan_skipped"] = [item for item in skipped if isinstance(item, str)]


def environment_flag(name: str, default: str) -> bool:
    value = os.environ.get(name, default)
    if value not in ("0", "1"):
        raise ValueError(f"{name} must be 0 or 1.")
    return value == "1"


st.title("Ask your repository")
st.caption(
    "Iterative evaluates multiple sources within a bounded search; other methods generate "
    "narrative answers. Model assessments, explanations and citations are not verified. "
    "Inspect the sources."
)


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
    if result["state"] in {"cancelling", "cancelled"}:
        state["index_cancel_requested"] = True
    elif result["state"] == "success":
        state["index_cancel_too_late"] = True
    else:
        state["index_cancel_not_accepted"] = True


def clear_index_cancel_state(state: dict) -> None:
    for key in ("index_cancel_requested", "index_cancel_too_late", "index_cancel_not_accepted"):
        state.pop(key, None)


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


try:
    api = rag_api_client()
    api.ensure_session()
    repository_status = api.repositories()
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
except (OSError, ValueError, APIClientError) as exc:
    stop_unavailable_scope()
    st.error(f"Repository API unavailable: {exc}")
    st.stop()
labels = {display_labels[repository.identity]: repository for repository in repositories}
options = (["All repositories"] if len(repositories) > 1 else []) + list(labels)
states = st.session_state.setdefault("repository_index_states", {})
configured_repository_ids = {repository.identity for repository in repositories}
index_build_notices = st.session_state.pop("index_build_notices", [])
for repository_id in set(states) - configured_repository_ids:
    removed_state = states[repository_id]
    if isinstance(removed_state, dict):
        label = removed_state.get("repository_label", repository_id)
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
if not repositories:
    for notice in index_build_notices:
        st.warning(notice)
    stop_unavailable_scope()
    st.error(
        "No repositories found. Mount a Git repository or a parent containing Git repositories."
    )
    st.stop()
for notice in index_build_notices:
    st.warning(notice)
api_index_build_active = bool(
    repository_status.get("index_build_active", False) if RAG_API_URL else False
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

with st.sidebar:
    selection = st.selectbox(
        "Repository",
        options,
        disabled=len(options) == 1,
        help="Select a repository to build its index, or query all repositories together.",
    )
    selected = labels.get(selection)
    scope = (selected,) if selected is not None else repositories
    index_status = st.container()
    pending_refreshes = [
        (repository_id, state)
        for repository_id, state in states.items()
        if isinstance(state, dict) and state.get("pending_index_build_request")
    ]
    for repository_id, state in states.items():
        if isinstance(state, dict) and state.pop("pending_index_build_cancelled", False):
            st.info(
                f"{state.get('repository_label', repository_id)}: Pending index refresh cancelled."
            )
    for repository_id, pending_state in pending_refreshes:
        label = pending_state.get("repository_label", repository_id)
        if st.session_state.get("answer_job") is not None:
            st.info(f"{label}: Refresh will start after your current answer finishes.")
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
    for repository_id, build_state in states.items():
        if not isinstance(build_state, dict) or not build_state.get("api_index_job"):
            continue
        label = build_state.get("repository_label", repository_id)
        if build_state.get("index_cancel_requested"):
            st.info(f"{label}: Index cancellation requested; waiting for the worker to stop.")
        elif build_state.get("index_cancel_too_late"):
            st.caption(f"{label}: Index build completed before cancellation.")
        elif build_state.get("index_cancel_not_accepted"):
            st.warning(f"{label}: Index cancellation was not accepted; the worker may continue.")
        else:
            st.info(f"{label}: Index build is running.")
            st.button(
                "Cancel index build",
                key=f"cancel_sidebar_index_{build_state['api_index_job']}",
                on_click=cancel_active_index_build,
                args=(repository_id,),
            )
    st.subheader("Model")
    answer_in_progress = st.session_state.get("answer_job") is not None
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
    model_column, load_column = st.columns([4, 1], gap="small", vertical_alignment="bottom")
    with model_column:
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
        )
    ready = not model_error and any(
        normalize_model_name(answer_model) == normalize_model_name(model)
        for model in installed_models
    )
    with load_column:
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
    search_method = st.selectbox(
        "Search method",
        ("Semantic", "Keyword", "Hybrid", "Iterative"),
        index=0,
        filter_mode=None,
        help=(
            "Semantic uses existing vector search. Keyword matches literal text. "
            "Hybrid merges both rankings. Iterative starts with Hybrid results, then "
            "uses the selected model for up to three whole-term literal searches, "
            "including identifiers, and reranks candidates against the full question. "
            "It evaluates multiple sources within a four-model-call maximum. "
            "Stack questions consider generic manifest and UI-source "
            "evidence without assuming packages or filenames. Lockfiles may still be selected. "
            "Results and citations need inspection."
        ),
    )
    st.subheader("Index")
    index_details = st.container()
    build_requested = st.button(
        "Build / refresh index",
        key="refresh_index",
        icon=":material/refresh:",
        use_container_width=True,
        disabled=(
            selected is None
            or not selected.available
            or st.session_state.get("answer_job") is not None
            or index_operation_active
        ),
    )
    if selected is None:
        st.caption("Select one repository to build or refresh its index. All indexes are required.")

for repository in repositories:
    states.setdefault(repository.identity, {})

if selected is not None and selected.available:
    directory = None
    index_pointer = None
    state = states[selected.identity]
    only_if_missing = not build_requested
    api_index = next(
        (
            item["index"]
            for item in repository_status["repositories"]
            if item["id"] == selected.identity
        ),
        {"state": "missing"},
    )
    build_should_be_requested = build_requested or (
        api_index["state"] == "missing" and not state.get("initial_index_attempted", False)
    )
    if build_should_be_requested and api_index_build_active and not state.get("api_index_job"):
        state["waiting_for_index_build"] = True
        if build_requested:
            state["pending_index_build_request"] = True
            state["repository_label"] = selected.label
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
    state.pop("index_build_error", None)
    try:
        api_job = rag_api_client().start_index_build(selected.identity)
        state["api_index_job"] = api_job["id"]
        clear_index_cancel_state(state)
        state["repository_label"] = selected.label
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
                state["repository_label"] = selected.label
            st.rerun()
        state["index_build_error"] = str(exc)

first_index_build = bool(
    selected is not None
    and selected.available
    and api_index["state"] == "missing"
    and (state.get("api_index_job") or state.get("waiting_for_index_build"))
    and st.session_state.get("answer_job") is None
)
if first_index_build:
    if state.get("api_index_job"):
        st.subheader("Building index")
        st.caption("You can cancel the build in the sidebar.")
    else:
        st.subheader("Waiting to build index")
        st.info(
            f"{selected.label}: Another index build is running. "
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
                st.caption(f"Could not check the active index build: {exc}")
                return
            if index_is_active:
                try:
                    if api_index_snapshot_changed(client):
                        st.rerun()
                except APIClientError as exc:
                    st.caption(f"Could not check published index generations: {exc}")
                st.caption(
                    "Another index build is running. Index actions will be "
                    "available when it finishes."
                )
                return
            current_repositories = {}
            pending_requests = any(
                state.get("waiting_for_index_build") and state.get("pending_index_build_request")
                for state in states.values()
            )
            if pending_requests and st.session_state.get("answer_job") is not None:
                st.caption("Refresh will start after your current answer finishes.")
                return
            if pending_requests:
                try:
                    repository_status = client.repositories()
                except APIClientError as exc:
                    st.caption(f"Could not verify the pending refresh repository: {exc}")
                    return
                current_repositories = {
                    item["id"]: item for item in repository_status.get("repositories", [])
                }
            for repository_id, repo_state in states.items():
                if not repo_state.pop("waiting_for_index_build", False):
                    continue
                if repo_state.pop("pending_index_build_request", False):
                    current_repository = current_repositories.get(repository_id)
                    if current_repository is None or not current_repository.get("available"):
                        label = (
                            current_repository.get("label")
                            if current_repository is not None
                            else repo_state.get("repository_label", repository_id)
                        )
                        notices = st.session_state.setdefault("index_build_notices", [])
                        notices.append(
                            f"{label}: Pending refresh cancelled because "
                            "the repository is unavailable."
                        )
                        repo_state.pop("initial_index_attempted", None)
                        st.rerun()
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
                                f"{current_repository['label']}: Another build started; "
                                "the refresh remains pending."
                            )
                            return
                        repo_state["index_build_error"] = str(exc)
                        notices = st.session_state.setdefault("index_build_notices", [])
                        notices.append(
                            f"{current_repository['label']}: Queued refresh could not start: {exc}"
                        )
                        continue
                    repo_state["api_index_job"] = api_job["id"]
                    clear_index_cancel_state(repo_state)
                    repo_state["repository_label"] = current_repository["label"]
                    repo_state["initial_index_attempted"] = True
                    st.rerun()
                repo_state.pop("initial_index_attempted", None)
            st.rerun()

        wait_for_index_build_slot()

    if not api_index_build_active and not any(
        state.get("waiting_for_index_build") for state in states.values()
    ):

        @st.fragment(run_every=1.0, key="watch-global-index-build")
        def watch_global_index_build():
            try:
                active = rag_api_client().index_build_active()
            except APIClientError as exc:
                st.caption(f"Could not check global index activity: {exc}")
                return
            if active:
                try:
                    if api_index_snapshot_changed(rag_api_client()):
                        st.rerun()
                except APIClientError as exc:
                    st.caption(f"Could not check published index generations: {exc}")
                st.caption(
                    "Another index build is running. Index actions will be "
                    "available when it finishes."
                )
                return
            try:
                if api_index_snapshot_changed(rag_api_client()):
                    st.rerun()
            except APIClientError as exc:
                st.caption(f"Could not check published index generations: {exc}")

        watch_global_index_build()

    for repository in repositories:
        state = states[repository.identity]
        api_job_id = state.get("api_index_job")
        if api_job_id:
            try:
                api_job = rag_api_client().job(api_job_id)
                if api_job["state"] in {"running", "cancelling"}:

                    @st.fragment(
                        run_every=0.5,
                        key=f"poll_index_{api_job_id}",
                    )
                    def poll_index_job(
                        job_id=api_job_id,
                        repo_state=state,
                        repo_label=repository.label,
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
                            st.caption(f"Could not refresh index status: {exc}")
                            return
                        if polled_job["state"] == "running":
                            progress = polled_job.get("progress", {})
                            elapsed = progress.get("elapsed")
                            elapsed_label = (
                                f" · {elapsed:.1f}s"
                                if type(elapsed) in {int, float} and elapsed >= 0
                                else ""
                            )
                            st.caption(
                                f"{repo_label}: Index build · "
                                f"{progress.get('phase', 'Starting')} "
                                f"{progress.get('completed', 0)}/{progress.get('total', 1)}"
                                f"{elapsed_label}"
                            )
                            completed = progress.get("completed")
                            total = progress.get("total")
                            if (
                                first_index_build
                                and repo_id == selected.identity
                                and type(completed) is int
                                and type(total) is int
                                and total > 0
                                and 0 <= completed <= total
                            ):
                                st.progress(completed / total, text="Current phase")
                        elif polled_job["state"] == "cancelling":
                            st.info(
                                "Index cancellation requested. Backend termination is "
                                "unconfirmed while the worker exits."
                            )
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
                    st.success(f"{repository.label}: Index ready.")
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
                    def retry_index_status(job_id=api_job_id, repo_label=repository.label):
                        try:
                            rag_api_client().job(job_id)
                        except APIClientError as retry_exc:
                            if retry_exc.code in {"unknown_job", "result_expired"}:
                                st.rerun()
                            st.error(f"{repo_label}: Could not refresh index status: {retry_exc}")
                            return
                        st.rerun()

                    retry_index_status()

loaded = []
loaded_generations = []
index_is_stale = False
loaded_bytes = 0
with index_status:
    for repository in scope:
        if RAG_API_URL:
            state = states[repository.identity]
            item = next(
                (
                    status
                    for status in repository_status["repositories"]
                    if status["id"] == repository.identity
                ),
                None,
            )
            if item is None:
                st.error(f"{repository.label}: Repository unavailable.")
                continue
            index_state = item["index"]
            if state.get("index_build_error"):
                if state["index_build_error"] == "Index build cancelled.":
                    st.warning(f"{repository.label}: Index build cancelled.")
                else:
                    st.error(
                        f"{repository.label}: Index build failed: {state['index_build_error']}"
                    )
                if state.get("last_scan_skipped"):
                    with index_details.expander("Files skipped during the failed build"):
                        for skipped_file in state["last_scan_skipped"]:
                            st.text(skipped_file)
            if not item["available"]:
                st.error(
                    f"{repository.label}: Repository not synced. Run repository-sync "
                    "for this repository."
                )
            elif index_state["state"] == "missing":
                if state.get("waiting_for_index_build"):
                    st.info(f"{repository.label}: Waiting for another index build to finish.")
                else:
                    st.info(
                        f"{repository.label}: Index not built. Select this repository "
                        "and Build / refresh index."
                    )
            elif index_state["state"] == "stale":
                index_is_stale = True
                if selected is None:
                    st.warning(
                        f"{repository.label}: Repository files changed. Select this repository "
                        "in the sidebar, then build / refresh its index."
                    )
                else:
                    st.warning(
                        f"{repository.label}: Repository files changed. Open the sidebar and "
                        "build / refresh its index before asking."
                    )
            elif index_state["state"] in {"incompatible", "unavailable"}:
                st.error(
                    f"{repository.label}: Index unavailable or incompatible. Refresh it explicitly."
                )
            elif index_state["state"] == "ready":
                loaded.append((repository, None, None, {}))
                loaded_generations.append((repository.identity, index_state["generation"]))
                if len(scope) > 1:
                    st.caption(repository.label)
                with st.container(horizontal=True, gap="small"):
                    st.badge("Index ready", icon=":material/check_circle:", color="green")
                    if index_state.get("skipped_file_count", 0):
                        st.badge(
                            f"{index_state['skipped_file_count']} files skipped",
                            icon=":material/warning:",
                            color="orange",
                        )
                with index_details:
                    if len(scope) > 1:
                        st.caption(repository.label)
                    if index_state.get("created_at"):
                        st.caption(f"Indexed: {index_state['created_at']}")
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
            continue

if first_index_build:
    st.stop()

if selected is not None and selected.available and api_index["state"] == "missing":
    build_error = states[selected.identity].get("index_build_error")
    if build_error == "Index build cancelled.":
        st.warning("Index build cancelled. Use the sidebar to retry.")
    elif build_error:
        st.error(f"Index build failed: {build_error}. Use the sidebar to retry.")

scope_ready = len(loaded) == len(scope)
if index_is_stale:
    if "last_search_failure" in st.session_state:
        for key in (
            "last_search_failure",
            "last_search_failure_scope",
            "last_search_failure_request",
            "last_failed_iterative_details",
        ):
            st.session_state.pop(key, None)
    if selected is None:
        st.warning(
            "Repository files changed. Select an affected repository in the sidebar, "
            "then build / refresh its index."
        )
    else:
        st.warning(
            f"Repository files changed for {selected.label}. Open the sidebar and "
            "build / refresh its index before asking again."
        )
    if "last_question_timings" in st.session_state and not st.session_state.get("answer_job"):
        st.caption(
            "Latest question timing (may be from another scope): "
            + timing_summary(st.session_state["last_question_timings"])
        )
elif not scope_ready:
    st.info("Ask is unavailable. Open the sidebar to check the index or build it.")
elif not ready:
    st.info(
        "Ask is unavailable until the model is ready. Open the sidebar to select "
        "an installed model or recheck model availability."
    )
elif pending_index_refresh and st.session_state.get("answer_job") is None:
    st.info(
        "Ask is unavailable while a refresh is pending. "
        "Cancel it in the sidebar or wait for it to start."
    )
elif index_operation_active and st.session_state.get("answer_job") is None:
    st.info("Ask is unavailable while an index build is running.")

job = st.session_state.get("answer_job")
if job and (
    selection != job["scope"] or loaded_generations != job["generations"] or not scope_ready
):
    if not job["cancelled"]:
        job["cancelled"] = True
        job["discarded"] = True
        try:
            rag_api_client().cancel_job(job["job_id"])
        except APIClientError:
            pass
        st.session_state["answer_notice"] = (
            "The scope or index changed; cancellation requested and the answer will be "
            "discarded. Backend termination is unconfirmed."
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
                    st.session_state["last_search_failure_request"] = (
                        job["scope"],
                        job["method"],
                        job["model"],
                        job["question"],
                    )
                    st.session_state["answer_notice"] = (
                        "The active answer job expired or is no longer known."
                    )
                    st.session_state.pop("answer_job", None)
                    st.rerun()
                st.session_state["answer_notice"] = str(exc)
        st.session_state["question_input"] = job["question"]
    elif "restore_question" in st.session_state:
        st.session_state["question_input"] = st.session_state.pop("restore_question")
    with st.container(key="question_design"):
        with st.form("question", border=False):
            question_column, button_column = st.columns([8, 1], vertical_alignment="center")
            with question_column:
                question = st.text_area(
                    "Question",
                    key="question_input",
                    placeholder="How does Instrumentation receive telemetry?",
                    height=68,
                    max_chars=MAX_QUESTION_CHARS,
                    label_visibility="collapsed",
                    disabled=job is not None,
                )
            with button_column:
                submitted = st.form_submit_button(
                    "Stopping..." if job and job["cancelled"] else "Stop" if job else "Ask",
                    type="primary",
                    icon=":material/stop:" if job else ":material/send:",
                    use_container_width=True,
                    disabled=(
                        job["cancelled"]
                        if job
                        else not scope_ready or not ready or index_operation_active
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

        st.session_state["restore_question"] = question
        for key in (
            "last_search_failure",
            "last_search_failure_scope",
            "last_search_failure_request",
            "last_failed_iterative_details",
            "last_question_timings",
            "last_question_timing_request",
            "answer_notice",
        ):
            st.session_state.pop(key, None)
        if RAG_API_URL:
            submitted_scope = "all" if selected is None else selected.identity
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
                st.session_state["last_search_failure_scope"] = selection
                st.session_state["last_search_failure_request"] = (
                    selection,
                    search_method,
                    answer_model,
                    question,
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
                "scope": selection,
                "generations": [tuple(generation) for generation in pinned_generations],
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
                    st.session_state.pop("answer_job", None)
                    st.rerun()
                st.session_state["answer_notice"] = (
                    f"Could not refresh answer status: {exc}. "
                    "The API job is unchanged; retrying status refresh."
                )
                st.info(st.session_state["answer_notice"])
                return
            state = api_job["state"]
            if (
                state not in {"running", "cancelling"}
                and job.get("discarded")
                and not job.get("stop_requested")
            ):
                st.session_state["answer_notice"] = (
                    "The answer was discarded because the repository scope or index changed."
                )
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
                    job["startup_failed"] = True
                    st.session_state["latest_answer_attempt"] = "failed"
                    st.session_state["last_search_failure"] = startup_error
                    st.session_state["last_search_failure_scope"] = job["scope"]
                    st.session_state["last_search_failure_request"] = (
                        job["scope"],
                        job["method"],
                        job["model"],
                        job["question"],
                    )
                    st.text(startup_error)
                phase = progress.get("phase", "Preparing")
                elapsed = progress.get("elapsed", 0)
                st.info(f"Answering question · {phase} · {elapsed:.1f}s")
                details = progress.get("details")
                if isinstance(details, dict) and details:
                    required_status_keys = {
                        "model_calls",
                        "rounds",
                        "stage",
                        "objective",
                        "required",
                        "gaps",
                        "distinctions",
                    }
                    if required_status_keys.issubset(details):
                        st.text(iterative_status(details))
                        stop_stage = details.get("stop_stage")
                        if stop_stage and stop_stage != details["stage"]:
                            st.text(stop_stage)
                        show_iterative_details(details)
                return
            if state == "cancelled":
                record_api_timings(job, api_job)
                st.session_state["latest_answer_attempt"] = "cancelled"
                st.session_state["answer_notice"] = (
                    "Cancellation requested; backend termination is unconfirmed."
                )
                st.session_state.pop("answer_job")
                st.rerun()
            if state == "failure":
                record_api_timings(job, api_job)
                error = api_job.get("error", {})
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
                st.session_state["last_search_failure_request"] = (
                    job["scope"],
                    job["method"],
                    job["model"],
                    job["question"],
                )
                st.session_state.pop("answer_job")
                st.rerun()
            if state == "success" and job.get("stop_requested"):
                record_api_timings(job, api_job)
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
            record_api_timings(job, api_job)
            st.session_state["latest_answer_attempt"] = "completed"
            if job["method"] == "Iterative":
                st.session_state["last_iterative_details"] = result["details"]
                st.session_state["last_iterative_evidence"] = result["evidence_numbers"]
                st.session_state["last_iterative_incomplete_lines"] = result[
                    "incomplete_source_numbers"
                ]
            st.session_state.pop("answer_job")
            st.rerun()
    elif "answer_notice" in st.session_state:
        st.info(st.session_state["answer_notice"])


question_panel()

if "last_failed_iterative_details" in st.session_state:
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

active_answer = st.session_state.get("answer_job") is not None
if (
    "last_question_timings" in st.session_state
    and (
        "last_search_failure" not in st.session_state
        or st.session_state.get("latest_answer_attempt") == "cancelled"
    )
    and not active_answer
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
        st.text(
            f"Timed request: {timing_model} · {timing_method} · {timing_scope} · {timing_question}"
        )

if (
    "last_search_failure" in st.session_state
    and "last_question_timings" in st.session_state
    and not index_is_stale
    and not active_answer
    and st.session_state.get("latest_answer_attempt") != "cancelled"
):
    st.caption(
        "Failed request timing: " + timing_summary(st.session_state["last_question_timings"])
    )

if "last_search_failure" in st.session_state and "last_search_failure_scope" in st.session_state:
    st.caption(f"Failed request scope: {st.session_state['last_search_failure_scope']}")

if "last_search_failure" in st.session_state and "last_search_failure_request" in st.session_state:
    scope, method, model, failed_question = st.session_state["last_search_failure_request"]
    st.text(f"Failed request: {model} · {method} · {scope} · {failed_question}")

if "last_search_failure" in st.session_state and "last_answer" not in st.session_state:
    st.error("Could not answer the question.")
    st.text(st.session_state["last_search_failure"])
    if st.button("Dismiss error", disabled=active_answer):
        for key in (
            "last_search_failure",
            "last_search_failure_scope",
            "last_search_failure_request",
            "last_failed_iterative_details",
            "last_question_timings",
            "last_question_timing_request",
        ):
            st.session_state.pop(key, None)
        st.rerun()

if "last_answer" in st.session_state:
    if st.button("Clear answer", disabled=active_answer):
        st.session_state.pop("last_answer")
        st.session_state.pop("mermaid_preview_cache", None)
        st.session_state.pop("last_answer_generations", None)
        st.session_state.pop("last_iterative_details", None)
        st.session_state.pop("last_iterative_evidence", None)
        st.session_state.pop("last_iterative_incomplete_lines", None)
        st.session_state.pop("last_search_failure", None)
        st.session_state.pop("last_search_failure_scope", None)
        st.session_state.pop("last_search_failure_request", None)
        st.session_state.pop("last_failed_iterative_details", None)
        st.session_state.pop("latest_answer_attempt", None)
        st.session_state.pop("last_question_timings", None)
        st.session_state.pop("last_question_timing_request", None)
        st.rerun()
    else:
        (
            answer_scope,
            answer_method,
            answer_model,
            answered_question,
            answer,
            sources,
        ) = st.session_state["last_answer"]
        answer_generations = st.session_state.get("last_answer_generations")
        if isinstance(answer_generations, list):
            if RAG_API_URL:
                current_indexes = {
                    item["id"]: item for item in repository_status.get("repositories", [])
                }
                pinned_repository_ids = {
                    repository_id for repository_id, _generation in answer_generations
                }
                answer_uses_old_index = (
                    answer_scope == "All repositories"
                    and set(current_indexes) != pinned_repository_ids
                ) or any(
                    repository_id not in current_indexes
                    or not current_indexes[repository_id]["available"]
                    or current_indexes[repository_id]["index"]["state"] != "ready"
                    or current_indexes[repository_id]["index"].get("generation") != generation
                    for repository_id, generation in answer_generations
                )
            else:
                answer_uses_old_index = answer_scope == selection and (
                    index_is_stale or loaded_generations != answer_generations
                )
            if answer_uses_old_index:
                st.warning(
                    f"This answer for {answer_scope} used an earlier index or repository scope. "
                    "Check status and build/refresh missing or stale indexes before asking again."
                )
        if answer_method == "Iterative" and "last_iterative_details" in st.session_state:
            details = st.session_state["last_iterative_details"]
            st.text(iterative_status(details))
            show_iterative_details(details)
        if active_answer and st.session_state["answer_job"].get("startup_failed"):
            st.warning(
                "Previous answer; the latest request failed to start. Cleanup is in progress."
            )
            st.text(st.session_state["last_search_failure"])
        elif active_answer:
            st.warning("Previous answer; a new request is in progress.")
        elif st.session_state.get("latest_answer_attempt") == "cancelled":
            st.warning("Previous answer; the latest request was stopped.")
        elif "last_search_failure" in st.session_state:
            st.warning("Previous answer; the latest request failed.")
            st.text(st.session_state["last_search_failure"])
        with st.container(border=True, key="answer_card"):
            answer_text, uncited = separate_citation_warning(answer)
            evidence_numbers = st.session_state.get("last_iterative_evidence", [])
            heading = (
                "Evidence status"
                if answer_method == "Iterative"
                and answer_text
                in ("Insufficient evidence", "No relevant source material was found.")
                else "Answer"
            )
            st.subheader(heading, icon=":material/auto_awesome:")
            with st.container(key="answer_metadata"):
                st.text(f"{answer_model} · {answer_method} · {answer_scope}", width="stretch")
            with st.container(key="answered_question"):
                st.text(answered_question, width="stretch")
            st.html(ANSWER_MARKDOWN.render(answer_text))
            if answer_method == "Iterative" and heading == "Answer":
                st.caption(
                    "Model-generated explanation; its relevance and support are not verified. "
                    "Inspect the sources."
                )
                if evidence_numbers:
                    st.text(
                        "Model-selected sources: " + " ".join(f"[{n}]" for n in evidence_numbers)
                    )
            if uncited:
                if answer_method == "Iterative" and heading == "Evidence status":
                    st.warning(
                        "Unverified model assessment: inspect the retrieved sources or try again.",
                        icon=":material/warning:",
                    )
                else:
                    st.warning(NO_CITATION_WARNING, icon=":material/warning:")
            if answer_method == "Iterative" and evidence_numbers:
                incomplete_numbers = st.session_state.get("last_iterative_incomplete_lines", [])
                if any(number in incomplete_numbers for number in evidence_numbers):
                    st.caption("Some source lines may be incomplete; inspect the evidence.")
                for evidence_number in evidence_numbers:
                    source = sources[evidence_number - 1]
                    chunk = source.chunk
                    evidence_label = "Selected source excerpt"
                    label = (
                        f"{evidence_label} [{evidence_number}] · {source.repository} · "
                        f"{chunk.path} · lines {chunk.start_line}-{chunk.end_line}"
                    )
                    with st.expander(label, expanded=False):
                        if evidence_number in incomplete_numbers:
                            st.warning("Some excerpt lines may be incomplete.")
                        st.caption("Inspect the original file for wider context.")
                        st.code(chunk.text, language=None, wrap_lines=True)
        st.subheader("Retrieved sources", icon=":material/description:")
        source_previews = []
        diagram_previews: list[DiagramPreview] = []
        for number, source in enumerate(sources, 1):
            chunk = source.chunk
            label = (
                f"[{number}] {source.repository} · {chunk.path} · "
                f"lines {chunk.start_line}-{chunk.end_line}"
            )
            remaining = MAX_DIAGRAM_PREVIEWS - len(diagram_previews)
            diagrams = extract_mermaid_blocks(chunk.text, maximum=remaining + 1)
            previews = [DiagramPreview(label, diagram) for diagram in diagrams[:remaining]]
            source_previews.append((label, previews, bool(diagrams), len(diagrams) > len(previews)))
            diagram_previews.extend(previews)
        active_diagrams = {diagram.code for diagram in diagram_previews}
        if diagram_previews:
            st.caption(
                "Only the first three complete Mermaid fences are previewed as PNGs by the "
                "local RAG API. Additional diagrams remain in the source text and are not "
                "rendered. Blocks split across chunks are not previewed."
            )
        else:
            st.session_state.pop("mermaid_preview_cache", None)
        for number, (source, (label, previews, has_diagram, limit_reached)) in enumerate(
            zip(sources, source_previews), 1
        ):
            source_label = label
            if has_diagram:
                source_label += " · Mermaid diagram"
                if limit_reached:
                    source_label += " (preview limit reached)"
            with st.expander(source_label, icon=":material/description:"):
                if answer_method == "Iterative" and number in st.session_state.get(
                    "last_iterative_incomplete_lines", []
                ):
                    st.warning("Some excerpt lines may be incomplete.")
                st.code(source.chunk.text, language=None, wrap_lines=True)
                if previews:
                    render_mermaid_previews(
                        api,
                        previews,
                        active_sources=active_diagrams,
                        retry_key=f"retry_mermaid_previews_{number}",
                    )
