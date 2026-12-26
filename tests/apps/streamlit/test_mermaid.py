from contextlib import contextmanager

from rag_ui.api_client import APIClientError
from rag_ui.mermaid import (
    DiagramPreview,
    PreviewBudget,
    extract_mermaid_blocks,
    render_mermaid_previews,
)


def test_extract_mermaid_fences_without_matching_nested_example():
    text = """\
```text
```mermaid
not a diagram
```

~~~Mermaid title="flow"
flowchart LR
  A --> B
~~~~

```mermaid
sequenceDiagram
  Alice->>Bob: Hello
"""

    assert extract_mermaid_blocks(text) == [
        "flowchart LR\n  A --> B",
    ]


def test_extract_mermaid_fences_respects_remaining_preview_budget():
    text = "\n".join(f"```mermaid\ngraph {number}\n```" for number in range(5))
    assert extract_mermaid_blocks(text, maximum=2) == ["graph 0", "graph 1"]
    assert extract_mermaid_blocks(text, maximum=0) == []


def test_previews_are_bounded_and_successes_are_reused(monkeypatch):
    calls = []

    class Client:
        def render_mermaid(self, source):
            calls.append(source)
            return b"png"

    monkeypatch.setattr("rag_ui.mermaid.st.subheader", lambda *_args: None)
    monkeypatch.setattr("rag_ui.mermaid.st.image", lambda *_args, **_kwargs: None)
    diagrams = [DiagramPreview(str(number), f"graph {number}") for number in range(5)]
    cache = {}
    render_mermaid_previews(Client(), diagrams, cache)
    render_mermaid_previews(Client(), diagrams, cache)

    assert calls == ["graph 0", "graph 1", "graph 2"]


def test_shared_preview_budget_bounds_images_and_caches_across_turns(monkeypatch):
    class Client:
        def render_mermaid(self, _source):
            raise AssertionError("Cached previews must not be rendered again.")

    images, notices = [], []
    monkeypatch.setattr("rag_ui.mermaid.st.subheader", lambda *_args: None)
    monkeypatch.setattr("rag_ui.mermaid.st.image", lambda image, **_kwargs: images.append(image))
    monkeypatch.setattr("rag_ui.mermaid.st.caption", notices.append)
    first_cache = {"first": b"123456"}
    second_cache = {"second": b"12345"}
    budget = PreviewBudget(10)
    render_mermaid_previews(
        Client(), [DiagramPreview("first", "first")], first_cache, budget=budget
    )
    render_mermaid_previews(
        Client(), [DiagramPreview("second", "second")], second_cache, budget=budget
    )
    assert images == [b"123456"]
    assert budget.remaining == 4
    assert second_cache == {}
    assert notices == ["Chat diagram preview memory limit reached; source remains visible."]


def test_previews_in_different_sources_share_cache_and_retry_keys(monkeypatch):
    calls = []
    retry_keys = []

    class Client:
        def render_mermaid(self, source):
            calls.append(source)
            raise APIClientError("unavailable", code="renderer_unavailable", status=503)

    def retry_button(_label, *, key):
        retry_keys.append(key)
        return False

    monkeypatch.setattr("rag_ui.mermaid.st.warning", lambda *_args: None)
    monkeypatch.setattr("rag_ui.mermaid.st.button", retry_button)
    cache = {"old": b"png"}
    active_sources = {"graph 1", "graph 2"}
    for _ in range(2):
        for number in (1, 2):
            render_mermaid_previews(
                Client(),
                [DiagramPreview(str(number), f"graph {number}")],
                cache,
                active_sources=active_sources,
                retry_key=f"retry_source_{number}",
            )

    assert calls == ["graph 1", "graph 2"]
    assert set(cache) == active_sources
    assert retry_keys == ["retry_source_1", "retry_source_2"] * 2


def test_failed_preview_does_not_skip_other_diagrams(monkeypatch):
    calls = []
    warnings = []

    class Client:
        def render_mermaid(self, source):
            calls.append(source)
            if source == "bad":
                raise APIClientError("unavailable", code="renderer_unavailable", status=503)
            return b"png"

    monkeypatch.setattr("rag_ui.mermaid.st.warning", warnings.append)
    monkeypatch.setattr("rag_ui.mermaid.st.subheader", lambda *_args: None)
    monkeypatch.setattr("rag_ui.mermaid.st.image", lambda *_args, **_kwargs: None)
    render_mermaid_previews(
        Client(), [DiagramPreview("bad", "bad"), DiagramPreview("good", "good")]
    )

    assert calls == ["bad", "good"]
    assert len(warnings) == 1


def test_failed_preview_is_not_retried_on_every_rerun(monkeypatch):
    calls = []

    class Client:
        def render_mermaid(self, source):
            calls.append(source)
            raise APIClientError("unavailable", code="renderer_unavailable", status=503)

    monkeypatch.setattr("rag_ui.mermaid.st.warning", lambda *_args: None)
    monkeypatch.setattr("rag_ui.mermaid.st.button", lambda *_args, **_kwargs: False)
    cache = {}
    diagrams = [DiagramPreview("bad", "bad")]
    render_mermaid_previews(Client(), diagrams, cache)
    render_mermaid_previews(Client(), diagrams, cache)

    assert calls == ["bad"]


def test_failed_preview_can_be_retried_explicitly(monkeypatch):
    calls = []
    pending = []

    class Client:
        def render_mermaid(self, source):
            calls.append(source)
            if len(calls) == 1:
                raise APIClientError("unavailable", code="renderer_unavailable", status=503)
            return b"png"

    @contextmanager
    def spinner(message):
        pending.append(message)
        yield

    monkeypatch.setattr("rag_ui.mermaid.st.spinner", spinner)
    monkeypatch.setattr("rag_ui.mermaid.st.warning", lambda *_args: None)
    monkeypatch.setattr("rag_ui.mermaid.st.button", lambda *_args, **_kwargs: True)
    monkeypatch.setattr("rag_ui.mermaid.st.rerun", lambda: None)
    monkeypatch.setattr("rag_ui.mermaid.st.subheader", lambda *_args: None)
    monkeypatch.setattr("rag_ui.mermaid.st.image", lambda *_args, **_kwargs: None)
    cache = {}
    diagrams = [DiagramPreview("bad", "bad")]
    render_mermaid_previews(Client(), diagrams, cache)
    render_mermaid_previews(Client(), diagrams, cache)

    assert calls == ["bad", "bad"]
    assert pending == ["Rendering Mermaid preview 1 of 1..."] * 2
    assert cache["bad"] == b"png"


def test_preview_shows_pending_status_while_rendering(monkeypatch):
    states = []

    @contextmanager
    def spinner(message):
        states.append(message)
        yield
        states.append("done")

    class Client:
        def render_mermaid(self, _source):
            assert states == ["Rendering Mermaid preview 1 of 1..."]
            return b"png"

    monkeypatch.setattr("rag_ui.mermaid.st.spinner", spinner)
    monkeypatch.setattr("rag_ui.mermaid.st.subheader", lambda *_args: None)
    monkeypatch.setattr("rag_ui.mermaid.st.image", lambda *_args, **_kwargs: None)
    render_mermaid_previews(Client(), [DiagramPreview("source", "graph TD")], {})
    assert states == ["Rendering Mermaid preview 1 of 1...", "done"]


def test_render_mermaid_preview_calls_shared_api_and_shows_accessible_image(
    monkeypatch,
):
    calls = []
    images = []
    labels = []

    class Client:
        def render_mermaid(self, source):
            calls.append(source)
            return b"validated-png"

    monkeypatch.setattr("rag_ui.mermaid.st.subheader", labels.append)
    monkeypatch.setattr(
        "rag_ui.mermaid.st.image",
        lambda image, **kwargs: images.append((image, kwargs)),
    )
    monkeypatch.setattr(
        "rag_ui.mermaid.st.iframe",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("iframe is unsafe")),
    )

    diagram = DiagramPreview("[1] README.md · lines 2-4", "flowchart LR\n  A --> B")
    render_mermaid_previews(Client(), [diagram])

    assert calls == ["flowchart LR\n  A --> B"]
    assert labels == ["Diagram preview: [1] README.md · lines 2-4"]
    assert images == [
        (
            b"validated-png",
            {
                "caption": "Rendered Mermaid diagram from [1] README.md · lines 2-4",
                "width": "stretch",
                "alt": "Mermaid diagram preview from [1] README.md · lines 2-4",
            },
        )
    ]


def test_unavailable_mermaid_renderer_is_explicit_and_does_not_fallback(monkeypatch):
    warnings = []
    iframe_calls = []

    class Client:
        def render_mermaid(self, _source):
            raise APIClientError(
                "renderer_unavailable: The Mermaid preview is unavailable.",
                code="renderer_unavailable",
                status=503,
            )

    monkeypatch.setattr("rag_ui.mermaid.st.warning", warnings.append)
    monkeypatch.setattr("rag_ui.mermaid.st.iframe", lambda *args, **kwargs: iframe_calls.append(1))

    render_mermaid_previews(Client(), [DiagramPreview("README.md", "flowchart LR")])

    assert warnings == [
        "Mermaid renderer is unavailable. The answer and retrieved sources remain available."
    ]
    assert iframe_calls == []


def test_general_mermaid_failure_does_not_claim_retrieved_sources(monkeypatch):
    warnings = []

    class Client:
        def render_mermaid(self, _source):
            raise APIClientError(
                "renderer_unavailable: The Mermaid preview is unavailable.",
                code="renderer_unavailable",
                status=503,
            )

    monkeypatch.setattr("rag_ui.mermaid.st.warning", warnings.append)

    render_mermaid_previews(
        Client(),
        [DiagramPreview("generated diagram", "flowchart LR")],
        repository_sources_available=False,
    )

    assert warnings == ["Mermaid renderer is unavailable. The Mermaid source remains available."]


def test_other_mermaid_api_errors_are_visible_without_echoing_source(monkeypatch):
    warnings = []
    source = "secret diagram source"

    class Client:
        def render_mermaid(self, _source):
            raise APIClientError(
                f"invalid_diagram: rejected {source}",
                code="invalid_diagram",
                status=422,
            )

    monkeypatch.setattr("rag_ui.mermaid.st.warning", warnings.append)

    render_mermaid_previews(Client(), [DiagramPreview("README.md", source)])

    assert warnings == [
        "Mermaid preview failed. Retry or inspect the original source. "
        "The answer and retrieved sources remain available."
    ]
    assert source not in warnings[0]
