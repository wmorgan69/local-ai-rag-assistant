"""Extract retrieved Mermaid blocks and request safe PNG previews from the RAG API."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

import streamlit as st

from rag_ui.api_client import APIClientError

_OPENING_FENCE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_CLOSING_FENCE = re.compile(r"^ {0,3}(?P<fence>`+|~+)[ \t]*$")
MAX_DIAGRAM_PREVIEWS = 3
MAX_CHAT_PREVIEW_BYTES = 32 * 1024 * 1024
MAX_PREVIEW_BYTES = 4 * 1024 * 1024
_PREVIEW_ERRORS = {
    "invalid_input": "The Mermaid source is invalid or exceeds the preview limit.",
    "request_cancelled": "The Mermaid preview was cancelled. Retry if needed.",
    "transport_error": "Could not reach the RAG API. Check the connection and retry.",
}


@dataclass(frozen=True)
class DiagramPreview:
    label: str
    code: str


@dataclass
class PreviewBudget:
    remaining: int = MAX_CHAT_PREVIEW_BYTES


class MermaidRenderer(Protocol):
    def render_mermaid(self, source: str) -> bytes: ...


def extract_mermaid_blocks(text: str, maximum: int = MAX_DIAGRAM_PREVIEWS) -> list[str]:
    """Return complete, fenced Mermaid blocks without scanning nested code fences."""
    if maximum <= 0:
        return []
    lines = text.splitlines()
    diagrams = []
    position = 0
    while position < len(lines):
        opening = _OPENING_FENCE.match(lines[position])
        if opening is None:
            position += 1
            continue

        fence = opening.group("fence")
        info = opening.group("info").strip().split(maxsplit=1)
        is_mermaid = bool(info) and info[0].casefold() == "mermaid"
        position += 1
        code = []
        closed = False
        while position < len(lines):
            closing = _CLOSING_FENCE.match(lines[position])
            if (
                closing is not None
                and closing.group("fence")[0] == fence[0]
                and len(closing.group("fence")) >= len(fence)
            ):
                closed = True
                break
            code.append(lines[position])
            position += 1
        if is_mermaid and closed and any(line.strip() for line in code):
            diagrams.append("\n".join(code))
            if len(diagrams) >= maximum:
                break
        position += 1
    return diagrams


def render_mermaid_previews(
    client: MermaidRenderer,
    diagrams: list[DiagramPreview],
    cache: dict[str, bytes | str] | None = None,
    *,
    active_sources: set[str] | None = None,
    retry_key: str = "retry_mermaid_previews",
    repository_sources_available: bool = True,
    budget: PreviewBudget | None = None,
) -> None:
    if cache is None:
        cache = st.session_state.setdefault("mermaid_preview_cache", {})
    selected = diagrams[:MAX_DIAGRAM_PREVIEWS]
    if active_sources is None:
        active_sources = {diagram.code for diagram in selected}
    for source in tuple(cache):
        if source not in active_sources:
            del cache[source]
    failures = set()
    retained_message = (
        "The answer and retrieved sources remain available."
        if repository_sources_available
        else "The Mermaid source remains available."
    )
    for index, diagram in enumerate(selected, 1):
        result = cache.get(diagram.code)
        if budget is not None and (
            isinstance(result, bytes)
            and len(result) > budget.remaining
            or result is None
            and budget.remaining < MAX_PREVIEW_BYTES
        ):
            cache.pop(diagram.code, None)
            st.caption("Chat diagram preview memory limit reached; source remains visible.")
            continue
        if result is None:
            try:
                with st.spinner(f"Rendering Mermaid preview {index} of {len(selected)}..."):
                    result = client.render_mermaid(diagram.code)
            except APIClientError as exc:
                result = exc.code or "api_error"
            cache[diagram.code] = result
        if isinstance(result, bytes) and budget is not None:
            if len(result) > budget.remaining:
                cache.pop(diagram.code, None)
                st.caption("Chat diagram preview memory limit reached; source remains visible.")
                continue
            budget.remaining -= len(result)
        if isinstance(result, str):
            failures.add(diagram.code)
            if result == "renderer_unavailable":
                st.warning(f"Mermaid renderer is unavailable. {retained_message}")
            else:
                message = _PREVIEW_ERRORS.get(
                    result, "Mermaid preview failed. Retry or inspect the original source."
                )
                st.warning(f"{message} {retained_message}")
            continue

        st.subheader(f"Diagram preview: {diagram.label}")
        st.image(
            result,
            caption=f"Rendered Mermaid diagram from {diagram.label}",
            width="stretch",
            alt=f"Mermaid diagram preview from {diagram.label}",
        )
    if failures and st.button("Retry failed Mermaid previews", key=retry_key):
        for source in failures:
            del cache[source]
        st.rerun()
