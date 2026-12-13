"""Streamlit interface for the local repository assistant."""

import json
import os
from http.client import HTTPException
from pathlib import Path, PureWindowsPath
from threading import Lock
from time import perf_counter
from urllib.error import URLError
from urllib.request import urlopen

import httpx
import requests
import streamlit as st
from markdown_it import MarkdownIt

from repo_rag.answer_worker import AnswerWorker
from repo_rag.answer_worker import answer as run_answer
from repo_rag.cpu_tuning import SynchronizedEmbeddings, cpu_tuning_session
from repo_rag.indexing import (
    INDEX_BUILD_LOCK,
    MAX_SCOPE_INDEX_BYTES,
    build_index,
    create_embeddings,
    index_directory,
    index_generation,
    index_storage_size,
    load_index,
)
from repo_rag.mermaid import DiagramPreview, extract_mermaid_blocks, render_mermaid_previews
from repo_rag.repository import discover_repositories
from repo_rag.retrieval import (
    MAX_QUESTION_CHARS,
    NO_CITATION_WARNING,
    separate_citation_warning,
)
from repo_rag.scanner import index_is_current, scan_repository

REPOSITORY = Path(os.environ.get("REPOSITORY_ROOT", "/repository"))
REPOSITORY_LABEL = os.environ.get("REPOSITORY_LABEL", str(REPOSITORY))
INDEX_DIR = Path(os.environ.get("INDEX_DIR", "/data/index"))
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434")
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL") or "qwen2.5-coder"
OLLAMA_MODELS = os.environ.get("OLLAMA_MODELS", "")
REPOSITORY_URL = os.environ.get("REPOSITORY_URL", "")
REPOSITORY_URLS = os.environ.get("REPOSITORY_URLS", "")
MANAGED_REPOSITORY = bool(REPOSITORY_URL or REPOSITORY_URLS)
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
    "{ border-color: #008cff; color: #008cff; }"
    ".st-key-load_model button { min-width: 44px; min-height: 44px; }"
    '.st-key-load_model button [data-testid="stMarkdownContainer"] '
    "{ position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; "
    "overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }"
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


class EmbeddingSlot:
    def __init__(self):
        self._lock = Lock()
        self._value = None

    def get(self, factory, model):
        with self._lock:
            if self._value is None:
                self._value = SynchronizedEmbeddings(factory(model))
            return self._value


@st.cache_resource
def embedding_slot():
    return EmbeddingSlot()


def embeddings():
    return embedding_slot().get(create_embeddings, EMBEDDING_MODEL)


@st.cache_data(ttl=10)
def model_status():
    try:
        with urlopen(f"{OLLAMA_URL}/api/tags", timeout=5) as response:
            data = json.load(response)
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ValueError("Invalid model list.")
        if any(
            not isinstance(entry, dict)
            or not isinstance(entry.get("name"), str)
            or not entry["name"].strip()
            for entry in data["models"]
        ):
            raise ValueError("Invalid model list.")
        return list(dict.fromkeys(entry["name"] for entry in data["models"])), None
    except (OSError, URLError, ValueError, KeyError) as exc:
        return [], str(exc)


def normalize_model_name(model: str) -> str:
    return model.removesuffix(":latest")


def load_model(model: str) -> None:
    response = requests.post(
        f"{OLLAMA_URL.rstrip('/')}/api/generate",
        json={"model": model, "stream": False},
        timeout=(5, 120),
    )
    response.raise_for_status()
    data = response.json()
    if isinstance(data, dict) and "error" in data:
        raise ValueError(f"Ollama model load failed: {data['error']}")
    if (
        not isinstance(data, dict)
        or data.get("done") is not True
        or data.get("done_reason") != "load"
    ):
        raise ValueError("Invalid Ollama model-load response.")


def configured_model_names() -> list[str]:
    models: list[str] = []
    seen: set[str] = set()
    for model in (OLLAMA_MODEL, *OLLAMA_MODELS.split(",")):
        name = model.strip()
        normalized = normalize_model_name(name)
        if name and normalized not in seen:
            models.append(name)
            seen.add(normalized)
    return models


@st.cache_data(ttl=30)
def model_allocation(model: str) -> tuple[str, str | None]:
    try:
        with urlopen(f"{OLLAMA_URL}/api/ps", timeout=5) as response:
            body = response.read(1024 * 1024 + 1)
        if len(body) > 1024 * 1024:
            raise ValueError("Running-model response exceeds 1 MiB.")
        data = json.loads(body)
        if not isinstance(data, dict) or not isinstance(data.get("models"), list):
            raise ValueError("Invalid running-model list.")
        for entry in data["models"]:
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get("name"), str)
                or not entry["name"].strip()
            ):
                raise ValueError("Invalid running-model list.")
            if normalize_model_name(entry["name"]) != normalize_model_name(model):
                continue
            size, vram = entry.get("size"), entry.get("size_vram")
            if type(size) is not int or size <= 0 or type(vram) is not int or vram < 0:
                raise ValueError("Invalid model allocation.")
            if vram == 0:
                return "CPU", None
            if vram >= size:
                return "GPU", None
            return "Mixed CPU/GPU", None
        return "Not loaded", None
    except (OSError, URLError, HTTPException, ValueError, KeyError) as exc:
        return "Unknown", str(exc)


def show_model_allocation(container, model: str) -> None:
    allocations = st.session_state.setdefault("model_allocations", {})
    if st.session_state.get("answer_job") is not None:
        allocation, error = allocations.get(model, ("Unknown", None))
    else:
        allocation, error = model_allocation(model)
        allocations[model] = (allocation, error)
    with container.container():
        st.caption(
            f"Model allocation (last checked): {allocation}",
            help=(
                "Ollama's allocation may change as models load or unload. Embeddings use CPU. "
                "Load or recheck the model, or ask a question, to refresh."
            ),
        )
        if error:
            st.text(f"Could not check model allocation: {error}")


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
        job["worker"].cancel()
    st.session_state["answer_notice"] = (
        "Repository configuration changed; cancellation requested and the answer will be "
        "discarded. Backend termination is unconfirmed."
    )

    @st.fragment(run_every=0.5)
    def wait_for_worker():
        if job["worker"].outcome()[0]:
            st.session_state.pop("answer_job", None)
            st.rerun()
        st.info(st.session_state["answer_notice"])

    wait_for_worker()


try:
    repositories = discover_repositories(
        REPOSITORY, single_url=REPOSITORY_URL, urls=REPOSITORY_URLS
    )
except (OSError, ValueError) as exc:
    stop_unavailable_scope()
    st.error(f"Repository configuration unavailable: {exc}")
    st.stop()
if not repositories:
    stop_unavailable_scope()
    st.error(
        "No repositories found. Mount a Git repository or a parent containing Git repositories."
    )
    st.stop()

legacy = (
    not REPOSITORY_URLS and len(repositories) == 1 and repositories[0].path == REPOSITORY.absolute()
)
labels = {}
for repository in repositories:
    label = repository.label
    if legacy and not MANAGED_REPOSITORY:
        label = PureWindowsPath(REPOSITORY_LABEL).name.removesuffix(".git") or REPOSITORY_LABEL
    if label == "All repositories" or label in labels:
        label = f"{label} ({repository.identity})"
    labels[label] = repository
options = (["All repositories"] if len(repositories) > 1 else []) + list(labels)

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
    st.subheader("Model")
    answer_in_progress = st.session_state.get("answer_job") is not None
    if answer_in_progress:
        installed_models, model_error = st.session_state["last_model_status"]
    else:
        with st.spinner("Checking local model..."):
            installed_models, model_error = model_status()
        st.session_state["last_model_status"] = (installed_models, model_error)
    model_options = configured_model_names()
    st.session_state.setdefault("answer_model", OLLAMA_MODEL)
    model_column, load_column = st.columns([1, 0.22], gap="small", vertical_alignment="bottom")
    with model_column:
        answer_model = st.selectbox(
            "Answer model",
            model_options,
            key="answer_model",
            accept_new_options=False,
            filter_mode=None,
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
            disabled=not ready or answer_in_progress,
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
        with st.spinner("Loading selected model..."):
            try:
                load_model(answer_model)
            except (requests.RequestException, ValueError) as exc:
                st.error("Could not load the selected model.")
                st.text(str(exc))
                if isinstance(exc, requests.Timeout):
                    st.caption("After a timeout, the model may still finish loading in Ollama.")
            else:
                st.caption("Load request completed. Current allocation is shown below.")
            finally:
                model_allocation.clear()
    allocation_status = st.empty()
    if ready:
        show_model_allocation(allocation_status, answer_model)
    if (
        st.button(
            "Recheck model",
            key="recheck_model",
            icon=":material/refresh:",
            use_container_width=True,
            disabled=answer_in_progress,
        )
        and not answer_in_progress
    ):
        model_status.clear()
        model_allocation.clear()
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
            "It evaluates multiple sources within a five-model-call maximum. "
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
        ),
    )
    if selected is None:
        st.caption("Select one repository to build or refresh its index. All indexes are required.")
    if MANAGED_REPOSITORY:
        st.caption(
            "Managed clone, mounted read-only. Run repository-sync to fetch updates explicitly."
        )
    else:
        st.caption(
            "Mounted read-only. Configure REPOSITORY_PATH to change the repository "
            "or parent folder."
        )

states = st.session_state.setdefault("repository_index_states", {})
for repository in repositories:
    states.setdefault(repository.identity, {})

if selected is not None and selected.available:
    directory = index_directory(INDEX_DIR, selected, legacy=legacy)
    index_pointer = directory / "current"
    state = states[selected.identity]
    only_if_missing = not build_requested
    should_build_index = st.session_state.get("answer_job") is None and (
        build_requested
        or (not index_pointer.is_file() and not state.get("initial_index_attempted", False))
    )
else:
    should_build_index = False

if should_build_index:
    state["initial_index_attempted"] = True
    state.pop("index_build_error", None)
    try:
        with INDEX_BUILD_LOCK:
            if not (only_if_missing and index_pointer.is_file()):
                reuse_embeddings = environment_flag("EMBEDDING_REUSE", "1")
                tune_cpu = environment_flag("EMBEDDING_CPU_TUNE", "0")
                progress = st.progress(0, text="Scanning repository files...")
                state.pop("last_scan_skipped", None)
                scan = scan_repository(selected.path)
                state["last_scan_skipped"] = scan.skipped
                progress.progress(5, text=f"Found {len(scan.files)} supported files.")
                progress.progress(10, text="Loading the local embedding model...")
                embedding_model = embeddings()

                def report_progress(stage: str, completed: int, total: int) -> None:
                    if stage == "embedding":
                        percent = 10 + int(80 * completed / total)
                        progress.progress(
                            percent,
                            text=f"Preparing embeddings: {completed:,} of {total:,}",
                        )
                    elif stage == "saving":
                        progress.progress(95, text="Saving the index...")
                    elif stage == "tuning":
                        percent = 10 + int(80 * completed / total)
                        progress.progress(percent, text="Tuning CPU embedding settings...")
                    elif stage == "reuse_unavailable":
                        st.warning(
                            "Existing file chunks could not be reused; rebuilding file chunks."
                        )

                with cpu_tuning_session(
                    embedding_model.backend, INDEX_DIR, enabled=tune_cpu
                ) as tune_embeddings:
                    metadata = build_index(
                        scan,
                        selected.path,
                        directory,
                        EMBEDDING_MODEL,
                        embedding_model,
                        on_progress=report_progress,
                        tune_embeddings=tune_embeddings,
                        reuse_embeddings=reuse_embeddings,
                    )
                progress.progress(100, text="Index ready.")
                state.pop("stale_index_created_at", None)
                state.pop("index_build_error", None)
                refresh_summary = metadata.get("refresh_summary")
                if (
                    isinstance(refresh_summary, dict)
                    and refresh_summary.get("mode") == "incremental"
                ):
                    st.success(f"{selected.label}: Index refresh complete.")
                    st.caption(
                        f"{refresh_summary['unchanged_files']} unchanged files · "
                        f"{refresh_summary['new_or_modified_files']} new or modified files · "
                        f"{refresh_summary['removed_or_ineligible_files']} removed or skipped files"
                    )
                else:
                    st.success(
                        f"{selected.label}: Full scan — {len(metadata['chunks'])} chunks indexed."
                    )
                if scan.skipped:
                    with st.expander(f"{len(scan.skipped)} skipped files"):
                        for item in scan.skipped:
                            st.text(item)
    except (
        OSError,
        RuntimeError,
        ValueError,
        requests.RequestException,
        httpx.HTTPError,
    ) as exc:
        state["index_build_error"] = str(exc)

loaded = []
loaded_generations = []
index_is_stale = False
loaded_bytes = 0
with index_status:
    for repository in scope:
        state = states[repository.identity]
        directory = index_directory(INDEX_DIR, repository, legacy=legacy)
        if not repository.available:
            st.error(
                f"{repository.label}: Repository not synced. Run repository-sync for this "
                "repository, then select Build / refresh index."
            )
            continue
        if state.get("index_build_error"):
            st.error(f"{repository.label}: Index build failed: {state['index_build_error']}")
            st.info(f"Select {repository.label}, then Build / refresh index to retry.")
            if state.get("last_scan_skipped"):
                with index_details.expander("Files skipped during the failed build"):
                    for item in state["last_scan_skipped"]:
                        st.text(item)
        if not (directory / "current").exists():
            st.info(
                f"{repository.label}: Index not built. Select this repository and "
                "Build / refresh index to enable questions."
            )
            continue
        try:
            generation = index_generation(directory)
            active_job = st.session_state.get("answer_job")
            if active_job is not None:
                cached = {
                    item[0].identity: (item, saved_generation)
                    for item, (_, saved_generation) in zip(
                        active_job["loaded"], active_job["generations"], strict=True
                    )
                }.get(repository.identity)
                if selection != active_job["scope"] or cached is None or cached[1] != generation:
                    st.info(f"{repository.label}: Index will be checked after the answer stops.")
                    continue
                _, index, chunks, metadata = cached[0]
            else:
                size = index_storage_size(directory, generation)
                if loaded_bytes + size > MAX_SCOPE_INDEX_BYTES:
                    st.error(
                        f"{repository.label}: The selected scope exceeds the index size limit. "
                        "Select fewer repositories or reduce indexed data and rebuild."
                    )
                    continue
                index, chunks, metadata = load_index(
                    directory, repository.path, EMBEDDING_MODEL, generation=generation
                )
                loaded_bytes += size
            if state.get("stale_index_created_at") == metadata["created_at"]:
                index_is_stale = True
                st.warning(
                    f"{repository.label}: Repository files changed. Select this repository "
                    "and refresh the index before asking."
                )
            else:
                loaded.append((repository, index, chunks, metadata))
                loaded_generations.append((repository.identity, generation))
                if len(scope) > 1:
                    st.caption(repository.label)
                with st.container(horizontal=True, gap="small"):
                    st.badge("Index ready", icon=":material/check_circle:", color="green")
                    if metadata.get("skipped"):
                        st.badge(
                            f"{len(metadata['skipped'])} files skipped",
                            icon=":material/warning:",
                            color="orange",
                        )
                with index_details:
                    if len(scope) > 1:
                        st.caption(repository.label)
                    st.caption(f"Indexed: {metadata['created_at']}")
                    refresh_summary = metadata.get("refresh_summary")
                    if (
                        isinstance(refresh_summary, dict)
                        and refresh_summary.get("mode") == "incremental"
                    ):
                        st.caption(
                            "Latest refresh: "
                            f"{refresh_summary['unchanged_files']} unchanged · "
                            f"{refresh_summary['new_or_modified_files']} new or modified · "
                            f"{refresh_summary['removed_or_ineligible_files']} removed or skipped"
                        )
                    if metadata.get("skipped"):
                        with st.expander("Skipped files"):
                            for item in metadata["skipped"]:
                                st.text(item)
                    if metadata.get("file_state") is None:
                        st.caption("Refresh once to enable faster metadata-only change checks.")
                    else:
                        st.caption("File selection and metadata are checked before each answer.")
        except (OSError, ValueError) as exc:
            st.error(
                f"{repository.label}: Index unavailable: {exc}. "
                "Select this repository and Build / refresh index."
            )

scope_ready = len(loaded) == len(scope)
if index_is_stale:
    st.warning("Repository files changed. Open the sidebar and select Build / refresh index.")
    if "last_question_timings" in st.session_state and not st.session_state.get("answer_job"):
        st.caption(
            "Latest question timing (may be from another scope): "
            + timing_summary(st.session_state["last_question_timings"])
        )
elif not scope_ready:
    st.info("Ask is unavailable. Open the sidebar to check the index or build it.")
elif not ready:
    st.info("Ask is unavailable until the local model is ready.")

job = st.session_state.get("answer_job")
if job and (
    selection != job["scope"] or loaded_generations != job["generations"] or not scope_ready
):
    if not job["cancelled"]:
        job["cancelled"] = True
        job["worker"].cancel()
        st.session_state["answer_notice"] = (
            "The scope or index changed; cancellation requested and the answer will be "
            "discarded. Backend termination is unconfirmed."
        )


@st.fragment(run_every=0.5 if job else None, key="question_panel")
def question_panel():
    job = st.session_state.get("answer_job")
    if job is not None:
        job["worker"].heartbeat()
        if job["worker"].cancelled() and not job["cancelled"]:
            job["cancelled"] = True
            st.session_state["answer_notice"] = (
                "The session lease expired; cancellation requested and backend termination "
                "is unconfirmed."
            )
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
                    disabled=job["cancelled"] if job else not scope_ready or not ready,
                )

    if submitted and job:
        if job["worker"].cancel():
            job["cancelled"] = True
            job["stop_requested"] = True
            st.session_state["answer_notice"] = (
                "Cancellation requested. Backend termination is unconfirmed; "
                "waiting for the local worker to finish."
            )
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
        slot = embedding_slot()
        submitted_scope = list(loaded)
        submitted_method = search_method
        submitted_model = answer_model
        submitted_all = selected is None
        embedding_factory = create_embeddings
        embedding_name = EMBEDDING_MODEL
        worker = AnswerWorker(
            lambda worker: run_answer(
                worker,
                question=question,
                method=submitted_method,
                model=submitted_model,
                base_url=OLLAMA_URL,
                loaded=submitted_scope,
                all_repositories=submitted_all,
                get_embeddings=lambda: slot.get(embedding_factory, embedding_name),
            ),
            lease_timeout_seconds=120,
        )
        new_job = {
            "worker": worker,
            "scope": selection,
            "generations": list(loaded_generations),
            "loaded": submitted_scope,
            "method": submitted_method,
            "model": submitted_model,
            "question": question,
            "cancelled": False,
        }
        st.session_state["latest_answer_attempt"] = "running"
        try:
            worker.start()
        except RuntimeError as exc:
            st.session_state["latest_answer_attempt"] = "failed"
            st.session_state["last_search_failure"] = str(exc)
            st.session_state["last_search_failure_scope"] = selection
            st.session_state["last_search_failure_request"] = (
                selection,
                submitted_method,
                submitted_model,
                question,
            )
            if worker.cancelled() and not worker.outcome()[0]:
                new_job["cancelled"] = True
                new_job["startup_failed"] = True
                st.session_state["answer_job"] = new_job
                st.session_state["answer_notice"] = (
                    "The answer worker could not start completely; cancellation requested "
                    "and backend termination is unconfirmed."
                )
            st.rerun()
        st.session_state["answer_job"] = new_job
        st.session_state.pop("answer_notice", None)
        st.rerun()

    if job:
        worker = job["worker"]
        done, result, error = worker.outcome()
        if worker.cancelled() and not job["cancelled"]:
            job["cancelled"] = True
            st.session_state["answer_notice"] = (
                "The session lease expired; cancellation requested and backend termination "
                "is unconfirmed."
            )
            st.rerun()
        snapshot = worker.snapshot()
        if not done:
            st.caption(
                "Stopping can take time. Cancellation requests a local stop; "
                "backend termination is unconfirmed."
            )
            if job["cancelled"]:
                st.info(st.session_state["answer_notice"])
            elif snapshot:
                elapsed = perf_counter() - snapshot.started
                st.info(f"Answering question · {snapshot.phase or 'Finishing'} · {elapsed:.1f}s")
                if job["method"] == "Iterative":
                    st.text(iterative_status(snapshot.details))
                    stop_stage = snapshot.details.get("stop_stage")
                    if stop_stage and stop_stage != snapshot.details["stage"]:
                        st.text(stop_stage)
                    show_iterative_details(snapshot.details)
            else:
                st.info("Preparing answer...")
            return

        if snapshot:
            st.session_state["last_question_timings"] = snapshot.timings
            st.session_state["last_question_timing_request"] = (
                job["scope"],
                job["method"],
                job["model"],
                job["question"],
            )
        st.session_state["latest_answer_attempt"] = (
            "cancelled" if job["cancelled"] and not job.get("startup_failed") else "failed"
        )
        if job.get("stop_requested"):
            st.session_state["answer_notice"] = (
                "Cancellation requested; backend termination is unconfirmed."
            )
        if not job["cancelled"]:
            try:
                current_generations = [
                    (
                        repository.identity,
                        index_generation(index_directory(INDEX_DIR, repository, legacy=legacy)),
                    )
                    for repository, _, _, _ in job["loaded"]
                ]
                if current_generations != job["generations"]:
                    raise ValueError("The index changed while answering. Ask again.")
                if error is not None:
                    raise error
                for identity, created_at in result.stale:
                    states[identity]["stale_index_created_at"] = created_at
                if result.stale:
                    raise ValueError(
                        "The search stopped because an index was out of date. "
                        "Refresh any stale index, then ask again."
                    )
                for repository, _, _, metadata in job["loaded"]:
                    try:
                        current = index_is_current(repository.path, metadata)
                    except (OSError, RuntimeError, ValueError) as exc:
                        raise ValueError(
                            f"{repository.label}: Could not check repository changes: {exc}. "
                            "Select this repository and Build / refresh index."
                        ) from exc
                    if not current:
                        states[repository.identity]["stale_index_created_at"] = metadata[
                            "created_at"
                        ]
                        raise ValueError(
                            f"{repository.label}: Repository files changed while answering. "
                            "Refresh the index, then ask again."
                        )
                if any(
                    index_generation(index_directory(INDEX_DIR, repository, legacy=legacy))
                    != generation
                    for (repository, _, _, _), (_, generation) in zip(
                        job["loaded"], job["generations"], strict=True
                    )
                ):
                    raise ValueError("The index changed while answering. Ask again.")
                st.session_state["last_answer"] = (
                    job["scope"],
                    job["method"],
                    job["model"],
                    job["question"],
                    result.answer,
                    result.sources,
                )
                st.session_state["latest_answer_attempt"] = "completed"
                if job["method"] == "Iterative":
                    st.session_state["last_iterative_details"] = result.details
                    st.session_state["last_iterative_evidence"] = result.evidence_numbers
                    st.session_state["last_iterative_incomplete_lines"] = (
                        result.incomplete_source_numbers
                    )
                else:
                    st.session_state.pop("last_iterative_details", None)
                    st.session_state.pop("last_iterative_evidence", None)
                    st.session_state.pop("last_iterative_incomplete_lines", None)
                st.session_state.pop("last_search_failure", None)
                st.session_state.pop("last_search_failure_scope", None)
                st.session_state.pop("last_search_failure_request", None)
                st.session_state.pop("last_failed_iterative_details", None)
            except Exception as exc:
                st.session_state["last_search_failure"] = str(exc)
                st.session_state["last_search_failure_scope"] = job["scope"]
                st.session_state["last_search_failure_request"] = (
                    job["scope"],
                    job["method"],
                    job["model"],
                    job["question"],
                )
                if job["method"] == "Iterative" and snapshot:
                    details = snapshot.details
                    details["candidate_assessments"] = []
                    details["stage"] = f"Request failed; last stage: {details['stage']}"
                    st.session_state["last_failed_iterative_details"] = details
                else:
                    st.session_state.pop("last_failed_iterative_details", None)
        st.session_state.pop("answer_job")
        model_allocation.clear()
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
                    evidence_label = (
                        "Supporting evidence" if heading == "Answer" else "Selected source"
                    )
                    label = (
                        f"{evidence_label} [{evidence_number}] · {source.repository} · "
                        f"{chunk.path} · lines {chunk.start_line}-{chunk.end_line}"
                    )
                    with st.expander(label, expanded=False):
                        if evidence_number in incomplete_numbers:
                            st.warning("Some excerpt lines may be incomplete.")
                        st.caption("Inspect the original file for wider context.")
                        st.code(chunk.text)
        st.subheader("Retrieved sources", icon=":material/description:")
        diagram_previews = []
        for number, source in enumerate(sources, 1):
            chunk = source.chunk
            label = (
                f"[{number}] {source.repository} · {chunk.path} · "
                f"lines {chunk.start_line}-{chunk.end_line}"
            )
            diagram_previews.extend(
                DiagramPreview(label, diagram) for diagram in extract_mermaid_blocks(chunk.text)
            )
            with st.expander(label, icon=":material/description:"):
                if answer_method == "Iterative" and number in st.session_state.get(
                    "last_iterative_incomplete_lines", []
                ):
                    st.warning("Some excerpt lines may be incomplete.")
                st.code(chunk.text)
        if diagram_previews:
            st.subheader("Mermaid diagram previews")
            st.caption(
                "Complete Mermaid fences in the retrieved excerpts are rendered locally. "
                "The source and citation remain above; "
                "blocks split across chunks are not previewed."
            )
            try:
                render_mermaid_previews(diagram_previews)
            except RuntimeError as exc:
                st.error(f"Could not render Mermaid previews: {exc}")
