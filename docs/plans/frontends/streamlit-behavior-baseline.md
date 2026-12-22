# Streamlit frontend behavior baseline

**Status:** Current-behavior reference, not a proposal or a claim that other
frontends are implemented. Recorded 2026-12-20.

This baseline summarizes the existing
[Streamlit app](../../../apps/streamlit/) for comparison when designing other
frontends. The current code and tests take precedence if this page drifts.
See the [Streamlit UX guide](../../ux/frontends/streamlit/README.md) for presentation,
the [Streamlit technical guide](../../technical/frontends/streamlit.md) for adapter
details, and the [API contract](../../technical/api.md) for exact requests,
lifecycle and limits. A future frontend should document any intentional
differences rather than silently claiming parity.

## Current user-facing behavior

| Area | Baseline |
|---|---|
| Repository | List configured repositories, availability and index state. A single repository disables the selector; multiple repositories also offer **All repositories**. A local Git root or immediate Git children of a parent are supported, as are explicitly synced managed clones. |
| Index | Attempt a missing index build for a selected, available individual repository. Allow per-repository build/refresh; All does not build and requires every configured repository to be available with a valid, current index. Show status, skipped files, progress, queued work, cancellation and errors. A refresh waits for the current session's answer. |
| Model | List configured answer models and their availability; provide explicit **Load model** and **Recheck model**, load progress and cancellation. Show last-observed allocation when known. Selection and recheck do not load or download models; loading can unload another model and does not guarantee GPU allocation. |
| Search | Offer Semantic, Keyword, Hybrid and Iterative methods, with Semantic as the default. Iterative search exposes planning and evidence details; its assessments are not independent verification. |
| Question | Accept a nonblank question up to 2,000 characters, subject to scope, index and model readiness. Show the current phase and elapsed time while answering, and provide cooperative **Stop**. Cancellation may take time and Ollama does not confirm when inference stops. |
| Answer | Show the captured question, model, method and repository scope with the answer, timings and warnings, including an uncited-answer warning. Preserve a previous answer when a subsequent attempt fails, label the failure and allow the answer to be cleared. Mark answers from earlier scopes or index generations. |
| Sources | Show retrieved source IDs, repository labels, relative paths and line ranges, with expandable excerpts. Iterative details distinguish search targets from answer requirements and show evidence selections and checked quotations. A citation or matching quotation does not prove factual support. |
| Mermaid | Request up to three PNG previews per answer for complete Mermaid fences in retrieved source excerpts through the shared API, retaining the original source. Default Compose includes the renderer. Split fences and model-generated diagrams are not previewed. |
| Errors and progress | Surface setup, API, unavailable repository/model, stale index, busy, cancellation and expired-operation states instead of silently substituting another scope or model. During a first build, show progress or a waiting/error state in place of the question form. |

Queued and active index controls remain available across repository selection
changes. Idle polling observes other sessions' build activity and index
generation changes. Managed clone updates are explicit commands, not automatic
background fetches. Displayed answers and choices belong to a Streamlit session;
they are not durable cross-session history.

## Boundaries and verification

Streamlit uses the authenticated local API for repository, model, index and
answer operations; it does not perform RAG work itself or let the browser
connect directly to the API. Repository content and model output are untrusted.
Answer rendering disables active HTML and links; source excerpts are displayed
as text. Mermaid previews require a restricted renderer behind the
API. See the [technical guide](../../technical/frontends/streamlit.md) for details.

The [Streamlit tests](../../../tests/apps/streamlit/) and
[API contract tests](../../../tests/python/api/test_api_contract.py) provide
deterministic coverage. They do not prove full deployment, real-model answer
quality or every visual state. See the
[UI/API separation status](../ui-api-separation-spec.md) for recorded
verification and outstanding limitations.

When adding or changing frontend behavior, update this baseline alongside the
implementation and relevant UX/API documentation. Compare other frontends
against the behavior and safety boundaries here, while allowing native
platform presentation and explicitly documented differences.
