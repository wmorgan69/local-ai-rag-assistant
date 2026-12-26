# Streamlit frontend behavior baseline

**Status:** Current-behavior reference, not a proposal or a claim that other
frontends are implemented. Recorded 2026-12-25.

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
| Index | In non-Agent repository modes, attempt a missing index build for a selected, available individual repository. Scoped Agent requires explicit builds. In All, group each repository's index status and details and allow an explicit build or refresh without changing scope; All starts no automatic builds and requires every configured repository to be available with a valid, current index. Show status, skipped files, progress, queued work, cancellation and errors. A refresh waits for the current session's answer. |
| Model | Select the configured answer model below the prompt in the pinned composer; the sidebar provides status, **Load model** and **Recheck model**, load progress and cancellation. Show last-observed allocation when known. Ask checks current backend allocation and preloads an installed, unloaded model within the same answer job, showing **Loading model**, elapsed time and an indeterminate spinner before continuing with the captured question; Stop cancels that job. Allocation-check or load failures preserve the question for retry. Selection and recheck do not load or download models; loading can unload another model and does not guarantee GPU allocation. |
| Search | Offer Semantic, Keyword, Hybrid, Iterative and experimental Agent, with Semantic as the default. One Agent defaults to no repository and can use one or All repositories. Its single harness adds scoped Hybrid retrieval and inspection when context is selected, alongside display-only code and Mermaid. General is removed without an alias. Neither Iterative assessments nor Agent activity is independent verification. |
| Question | Accept a nonblank question up to 2,000 characters, subject to model readiness; repository/index readiness is required for repository modes and for Agent when a repository is selected. **Example prompts** offers a shared repository list or general examples for repository-free Agent; selecting an example replaces the draft without submitting. Show the current phase and elapsed time while answering, and provide cooperative **Stop**. Cancellation may take time and Ollama does not confirm when inference stops. |
| Answer | Show chronological user/assistant turns with captured model, method, scope, timings and warnings. Repository answers may include an uncited-answer warning. Repository-free Agent is labeled model-generated, unverified and not repository-grounded, without repository citations or the no-citation warning; scoped Agent carries validated evidence associations. Failed and cancelled turns retain labeled partial output without replacing previous answers. Mark repository answers from earlier scopes or index generations. |
| Sources and activity | Show retrieved source IDs, repository labels, relative paths and line ranges, with expandable excerpts. Iterative details distinguish search targets from answer requirements and show evidence selections and checked quotations. Agent show ordered activity with action status, bounded requests/results and available stop reason and counts. Scoped Agent display actions identify their selected evidence. A citation or matching quotation does not prove factual support. |
| Mermaid | In the answer and source cards, request up to three PNG previews for complete Mermaid fences, with generated Agent answer diagrams before retrieved source diagrams. Agent also shows validated `show_mermaid` output live and previews up to three such display-action diagrams separately. Retain source if rendering fails or a limit is reached; generated diagrams are unverified. Default Compose includes the renderer. Split fences are not previewed. |
| Errors and progress | Surface setup, API, unavailable repository/model, stale index, busy, cancellation and expired-operation states instead of silently substituting another scope or model. During a first build, repository modes show progress or a waiting state in place of the question input. Agent shows index progress when applicable and keeps the question input visible; scoped Agent cannot Ask until its repository is ready, while repository-free Agent remains available. |

### Example prompts and submission

The [example prompts specification](../example-prompts-spec.md) records the
exact fixed lists. Scoped Agent and the other modes share repository examples;
Agent without a repository uses general examples. Opening or closing the control
or changing modes preserves the draft. Selecting an example replaces it,
closes the control and leaves the text editable; it does not submit or start
an index operation. Example choices and the question are disabled during an
active or cancelling answer. When Ask is enabled, Ctrl+Enter submits the
current draft from anywhere in the app; the shortcut does not activate Stop.

### Unified Agent

The [agent harness specification](../agent-harness-spec.md) describes the
server-side contracts and limits. One Agent defaults to **No repository**,
works without successful repository discovery or an index, and optionally uses
one or All repositories with current indexes. Selected context and index
readiness are independent; unavailable retrieval is not a general-answer fallback.
Scoped search, inspection and
validated code/diagram display share up to four tool executions and five model
decisions; scoped display events associate their output with selected evidence.
Code is displayed as text, never executed or saved.

Agent shows validated code and Mermaid source as activity arrives, labeled
partial and unverified until completion; partial output remains visible after
failure or cancellation. The activity trace is not private model reasoning
or proof of correctness. A changed scope or index generation during an answer
requests cancellation and discards the affected result; backend termination is
not confirmed. Previous answers retain their submitted scope and generation,
or are labeled unknown/unconfirmed when that attribution is unavailable.

Queued and active index controls remain available across repository selection
changes. Idle polling observes other sessions' build activity and index
generation changes. In repository-free Agent, discovery is not repeated on
every rerun: **Refresh repository list** explicitly retries it. Owned index jobs
and queued refreshes continue to be monitored, but repository-backed previous
answers show unconfirmed freshness when repository status was not refreshed.
Managed clone updates are explicit commands, not automatic background fetches.
Displayed answers and choices belong to a Streamlit session; they are not
durable cross-session history.

### Chat history and New chat

Every search mode retains the latest 20 terminal turns in Streamlit session
state. A notice reports removed earlier turns. Changing mode, repository or
model does not relabel saved questions, sources, activity or timing footers.
Each turn has independent diagram previews. History is presentation-only:
the API receives only the latest question and captured scope, not earlier turns.

PNG previews across retained turns and active Agent output share a 32 MiB
budget. When reached, the UI reports the limit and retains diagram source
without a preview. Active activity is outside the composer; changing scope or
index discards affected partial content, unlike an ordinary Stop.

The composer is bottom-pinned, with its own scrolling
when expanded content exceeds 45% of the viewport height. Example
prompts replace only the draft. Its model selector applies to the next turn.
**New chat** clears history, draft and displayed
answer/error state while preserving selected controls, repository configuration,
persisted indexes and models. It is disabled during an answer or index operation
and does not cancel work. History is not durable across Streamlit sessions.

The current Streamlit presentation uses a compact **Chat** header with the
existing **New chat** action, a slate/teal palette, a width-constrained
conversation, visible keyboard focus and an icon-only Ask/Stop control with its
accessible text and tooltip retained. The composer stacks its model and example
controls at narrow widths. These are implemented presentation details; the
Modern Console concept remains a static visual reference, not evidence for its
sample content or unimplemented controls.

## Related visual concepts

These are illustrative design references, not screenshots or evidence that
their layouts and interactions are implemented. The current behavior above
and the code take precedence. See the [UX concepts guide](../../ux/README.md)
for details and limitations.

### Historical Agent context concept

The [Agent context concept](../../ux/concepts/v2/general-repository-context.svg)
illustrates the older separate General mode. The current Agent combines its
display-only capabilities with scoped retrieval, including All repositories.
The illustration's mode names and banner are historical, not current UI evidence.

![Proposed General screens with optional repository context and index states.](../../ux/concepts/v2/general-repository-context.svg)

### Repository modes

The [repository modes concept](../../ux/concepts/v2/repository-modes.svg)
illustrates repository selection, answers and sources, plus Iterative and Agent
details. Its examples and layouts are fictional.

![Proposed repository-mode screens and search activity details.](../../ux/concepts/v2/repository-modes.svg)

### Multiple-repository index details

The [multiple-repository index concept](../../ux/concepts/v2/multiple-repository-index.svg)
illustrates grouping each repository's status, skipped files and refresh
details. Streamlit groups these details; the concept is not a screenshot.
Each group names its repository once in the heading. Its **Skipped files**,
**Build index** and **Refresh index** controls do not repeat the repository name.
Detailed index-build progress and cancellation controls belong in the sidebar.
The main area shows one compact indexing or cancellation notice, without a
duplicate progress bar or generic index-readiness notice while a build is active.

![Proposed wide and narrow sidebars with grouped repository index details.](../../ux/concepts/v2/multiple-repository-index.svg)

### Refresh from All repositories

The [refresh concept](../../ux/concepts/v2/all-repositories-refresh.svg)
illustrates an action on a stale repository without changing the All selection,
with progress and cancellation. Streamlit supports explicitly starting an
affected repository's build or refresh from All; the layout remains illustrative.

![Proposed per-repository refresh action and progress while All repositories is selected.](../../ux/concepts/v2/all-repositories-refresh.svg)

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
