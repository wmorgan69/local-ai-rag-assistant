# UX design references

This page describes shared product-level UX goals and visual proposals. Each UI
can realize them using its native patterns; UI-specific layouts, implementation
status and intentional differences belong in that UI's guide, such as
[Streamlit UX](frontends/streamlit/README.md) and the proposed
[.NET Avalonia desktop UX](frontends/dotnet-avalonia/README.md).

## Concept versions

| Version | Status | Scope |
| --- | --- | --- |
| [v1](#v1--current-shared-visual-references) | Current reference | Existing shared desktop, mobile and detail concepts. |
| [v2](#v2--proposed-context-and-repository-modes) | Design reference; context flow implemented in Streamlit | Earlier General concepts inform the unified Agent with none/one/All context and grouped repository indexes. |

Version labels describe design concepts, not application releases. v2 does not
supersede unrelated v1 concepts. Assets are grouped in the [v1](concepts/v1/)
and [v2](concepts/v2/) folders.

## v1 — Current shared visual references

The [desktop and mobile high-fidelity concept](concepts/v1/hidef-desktop-mobile.png),
[answer-card detail](concepts/v1/hidef-answer-card.png),
[model-load concept](concepts/v1/hidef-model-load.png), and
[example-prompts concept](concepts/v1/hidef-example-prompts.png) are static,
AI-generated design proposals, not screenshots of a working application. The
example-prompts concept proposes mode-specific lists whose selections fill the
question box without submitting it. The
[answer-progress concept](concepts/v1/answer-progress.svg) and
[answer-results concept](concepts/v1/answer-results.svg) are additional static
proposals based on Streamlit's phase, timing, answer and source presentation.
The [source diagram concept](concepts/v1/source-diagram-preview.svg) illustrates
the shared source-level preview and collapsed-source indicator.
The answers, source
paths, line numbers, timestamps and status indicators shown are illustrative
and have not been verified against the simulator. Use them as shared visual
references, not as canonical specifications for every UI. The files are grouped
in the shared [concepts](concepts/) folder.

![Desktop and mobile concept showing repository status, a question, an answer, and retrieved sources.](concepts/v1/hidef-desktop-mobile.png)

![Answer-card concept showing metadata, the question, answer text and an uncited-answer warning.](concepts/v1/hidef-answer-card.png)

![Model-load concept showing a load control beside the answer-model selector and allocation status.](concepts/v1/hidef-model-load.png)

![Example-prompts concept showing repository and general-mode lists beside editable question boxes.](concepts/v1/hidef-example-prompts.png)

![Answer-progress concept showing an active phase, elapsed time, iterative-search activity and Stop action.](concepts/v1/answer-progress.svg)

![Answer-results concept showing answer metadata, timing details and an expandable source excerpt.](concepts/v1/answer-results.svg)

![Source diagram concept showing a collapsed source marked as containing a diagram and an expanded source with its excerpt and preview.](concepts/v1/source-diagram-preview.svg)

## v2 — Proposed context and repository modes

In the earlier context and repository-mode concepts, sidebar controls appear
in this order: **Search & answer mode**, **Context / repository**,
**Answer model**, then **Index**. The Modern Console concept instead proposes
sidebar status and a model selector in the composer footer. Agent offers no
repository, one repository or All in the context area; repository modes use
that area for repository selection. Keep the
question draft and previous answer when switching modes, and continue to
identify the previous answer by its captured model, mode and scope. Provide
appropriately sized touch targets on narrow screens.

### General with repository context

The [General context concept](concepts/v2/general-repository-context.svg)
remains a historical proposal, not a screenshot or pixel-level specification.
General is now replaced by one context-driven Agent in Streamlit/API; the
surrounding desktop/mobile layouts, example question, answer, source path and
line numbers are illustrative. The dark visual style follows the existing
concepts; exact layouts remain frontend-specific. Avalonia and the proposed VS
Code client do not implement repository-free Agent parity.

![Proposed desktop and mobile General context screens, including no repository, a selected repository, and missing or stale index states.](concepts/v2/general-repository-context.svg)

- **No repository:** Default Agent to the repository-free experience.
  Label its output unverified and not repository-grounded; no index is required.
- **Selected repository:** The implemented Streamlit/API path allows one or All
  explicitly selected, discovered repositories with current indexes. Identify
  the captured scope on the answer and use bounded search and inspection. Do
  not infer the scope from the question or silently search another repository;
  All captures the complete configured set; every index must be current.
- **Evidence and output:** Associate validated code and Mermaid display actions
  with selected evidence, and show source paths, line ranges and inspectable
  excerpts. Citations and generated explanations, code and diagrams still need
  user verification. Insufficient evidence after a display action fails with
  partial output rather than discarding provenance. The activity timeline can
  show search, inspection and display actions.
- **Index unavailable:** Show missing and stale index states with an explicit
  build or refresh action. Disable repository-grounded Ask until the selected
  index is ready; switching to no repository is an explicit user choice.
- **Responsive layout:** On narrow screens, stack mode, context, model, index
  status, question, answer and sources. Keep scope and warnings visible
  without relying on color alone.

The implementation supports repository-free Agent when no repository is
selected and does not change other repository modes. Streamlit captures the
mode, context/repository, model and index state with a submitted answer; a
previous result remains associated with its captured context if controls
change. The v2 visual layouts remain design references, not an implemented
shared frontend contract.

### Agent chat

The [Modern Console concept](concepts/v2/modern-console-hidef.png) proposes a
compact chat-first layout with a chat title, New chat action, slate surfaces,
teal accents, an activity row and a pinned composer with model selection and
example prompts. It is a static,
AI-generated design reference, not a screenshot or a pixel-level contract.
Streamlit presents **Chat** in a compact toolbar pinned below the app header,
with a visible save state and an icon-only plus action for **New chat**. The
button retains its accessible name and tooltip. The redundant “Ask your
repository” intro is omitted from the active chat view. The pinned composer
and actual mode, scope, readiness and error controls remain. The image's
sample answer and illustrative activity/source details are not evidence of
implemented functionality.
Streamlit implements session history and **New chat** for every mode, with
explicit local saving, reopening, individual deletion and clear-history
controls. Saved transcripts remain separate from model context. The model
selector remains in the bottom composer and model status and loading remain in
the sidebar.

The example's product/version title, answer, source, status and controls are
illustrative. Its sample source omits line numbers and labels the model where a
repository belongs; actual sources keep repository attribution and line ranges.
The desktop example also omits a search-mode control. The image does not
establish additional functionality.

![Modern Console concept showing a compact Chat header with New chat, desktop and mobile chat layouts, activity, sources and an integrated composer.](concepts/v2/modern-console-hidef.png)

#### Live Streamlit comparison

The [desktop capture](evidence/modern-console-desktop.png) and
[mobile capture](evidence/modern-console-mobile.png) show the actual Streamlit
interface at 1313x983 and 390x844 CSS pixels. The local app was backed by a
synthetic API fixture: the displayed repository, answer, timing and citation
are fabricated and are not model output or verified repository evidence.

The implementation matches the concept's compact chat heading, dark slate and
teal treatment, pinned toolbar and composer, and saved-history controls. The
framework-generated **Deploy** action remains in Streamlit's app header because
the app cannot move it into the native overflow menu through a supported API.
The interface retains Streamlit's sidebar for mode, repository, index and model
status instead of moving all status into the conversation. On mobile, history
remains inside the Streamlit sidebar opened from the header rather than using
the concept's dedicated history drawer; a visible hint directs users to the
top-left sidebar control, and the chat and composer stack into the narrow
viewport. The redundant context caption is hidden in the mobile toolbar to keep
it compact; the saved status and history disclosure remain visible.
These captures document the current UI, not a pixel-match claim or a substitute
for checking a real model response and source citation.

The [model-loading-on-Ask concept](concepts/v2/model-loading-on-ask-hidef.png)
proposes removing the sidebar model section and showing model selection in the
composer. When Ask needs to load an installed model, the active turn shows
indeterminate loading, elapsed time and Stop before continuing automatically.
The image is a static AI-generated desktop proposal, not an implemented screen
or an actual animation; its repositories, question, model and timing are
illustrative. Current Streamlit model status and explicit load/recheck controls
remain in the sidebar. See the [harness specification](../plans/agent-harness-spec.md)
for the proposed behavior and failure states.

![Proposed desktop chat showing model loading in the active turn and the model selector in the composer, with no model section in the sidebar.](concepts/v2/model-loading-on-ask-hidef.png)

The [chat-history concept](concepts/v2/chat-history-hidef.png) proposes a
locally saved conversation list in the desktop sidebar and a mobile history
drawer. It is a static AI-generated design reference, not a screenshot or
pixel-level contract. Streamlit implements its equivalent using the sidebar
history expander, including on narrow screens. Saving is explicit; later turns
automatically update an explicitly saved chat. Saved chats include questions,
answers and cited excerpts, remain in the local app's SQLite store, and are
never sent to the model as previous-turn context. The local app is single-user
and does not encrypt the store. The sample source incorrectly labels the model
as a repository and omits line numbers. See the
[harness specification](../plans/agent-harness-spec.md) for storage location,
ownership, limits, deletion and privacy behavior.

![Proposed desktop chat history list and mobile history drawer alongside a conversation.](concepts/v2/chat-history-hidef.png)

- **Chat-first layout:** Show turns as a user/assistant conversation while
  keeping mode, repository scope and index controls in the sidebar. Put the
  answer-model dropdown in a compact composer footer directly below the prompt
  input, on desktop and mobile.
- **Captured turn scope:** Associate each turn with the submitted Agent
  context, model and repository freshness; changing controls does not rewrite
  the scope of earlier answers.
- **Agent activity:** Keep bounded search and inspection actions visible, but
  do not present the activity trace as proof of factual support.
- **Sources:** Attach repository labels, relative paths and line ranges to each
  answer, with inspectable excerpts and explicit citation verification.
- **Pinned composer:** Keep the next question draft, example prompts, model
  selector and Ask control available across desktop and narrow-screen layouts.
  The model selector applies to the next turn and is not duplicated in the
  sidebar.
- **No repository support:** The repository context may be none or selected
  repositories according to the implemented Agent scope. The concept does not
  imply that Agent history or repository context is automatically shared with
  later turns unless conversation context is explicitly implemented and
  disclosed.

### Repository modes

The [repository modes concept](concepts/v2/repository-modes.svg) shows the
same visual direction for Semantic, Keyword, Hybrid, Iterative and experimental
Agent. Its desktop and mobile examples show Hybrid, with additional details
for Iterative and Agent. The layout is a proposal, not a screenshot; the
question, answer, repository, paths and line numbers are illustrative.

![Proposed desktop and mobile Hybrid screens with cited sources, plus mode, Iterative and Agent details.](concepts/v2/repository-modes.svg)

- Other repository modes retain explicit selection and index readiness;
  Agent has the unified none/one/All context control.
- Show the captured model, mode and scope, and let users inspect source
  excerpts. Cite evidence without implying that citations verify the answer.
- Explain the retrieval trade-offs and show Iterative or Agent activity when
  relevant. Surface missing or stale indexes, insufficient evidence and
  uncited-answer warnings without silently changing modes or scope.

### Multiple-repository index details

The [multiple-repository index concept](concepts/v2/multiple-repository-index.svg)
shows the search mode, repository selector and model controls above grouped
index state, skipped-file count, indexed time, refresh summary and expandable
details. Streamlit groups repository details; the wide and narrow layouts use
fictional names and data and are not screenshots.

![Proposed wide and narrow sidebars with search mode, repository and model controls above grouped index details.](concepts/v2/multiple-repository-index.svg)

- Keep each repository label and its status adjacent to its own details so
  skipped files and refresh information cannot be confused between repositories.
  Show status and counts as text, not color alone.
- Allow skipped-file details to expand within their repository group. Wrap long
  names and paths on narrow screens, and expose clear labels, keyboard
  operation and visible focus in an implementation.
- **All repositories** requires every configured repository to be available
  with a current index; it starts no builds automatically. Streamlit offers
  explicit per-repository build or refresh actions from All. Preserve progress,
  errors and cancellation states rather than replacing them with a ready-state
  summary.

#### Refresh from All repositories

The [refresh concept](concepts/v2/all-repositories-refresh.svg) illustrates an
explicit **Refresh index** action inside a stale repository's group while
**All repositories** stays selected. Streamlit supports an explicit action for
the affected repository; selecting All never starts a build by itself. The
second panel illustrates progress and cancellation, not a completed build.

![Proposed stale index refresh action and in-progress state under All repositories.](concepts/v2/all-repositories-refresh.svg)

- Keep Ask unavailable until every repository is available with a current
  index. Show the affected repository and its progress, cancellation or error
  without silently changing the selected scope.
- Surface a queued or unavailable action when another operation prevents a
  refresh; do not imply that work started. For a missing index, use an explicit
  **Build index** action rather than labeling it a refresh.
- The visual layout is a design reference; see the Streamlit UX guide for
  actual presentation and operational states.

## Shared experience goals

- **Header:** Identify the application clearly as Repository Assistant.
- **Repository status:** Show repository selection, index health and skipped-file warnings together, with an explicit refresh action. Build a missing index when an individual repository is selected and show staged progress.
- **Local model status:** List answer models configured by `OLLAMA_MODEL` and `OLLAMA_MODELS`, show each selected model's installed readiness and last-checked Ollama-reported CPU/GPU allocation, and report missing models and connection errors clearly. Provide explicit load and recheck actions. Loading may unload another model, never downloads models, and does not guarantee GPU allocation. Unconfigured installed models are not listed. A model that is not loaded has no current allocation; embeddings use CPU.
- **Question and answer:** Clearly separate the answered question from the answer text. For repository answers, distinguish any uncited-answer warning and indicate insufficient evidence. Label repository-free Agent unverified and not repository-grounded, without a repository-citation warning; scoped Agent identifies captured repositories and evidence. Preserve cooperative cancellation and its unconfirmed inference-stop warning.
- **Timing:** Show the active phase with live elapsed seconds, then repository-check, retrieval, model-response and total timings. A slow model should be distinguishable from a repository check.
- **Search and answer mode:** Offer Semantic (default), Keyword, Hybrid, Iterative and one experimental Agent. Streamlit Agent defaults to display-only no-repository context; one or All repositories with current indexes add bounded Hybrid search, inspection and evidence-associated displays. Avalonia currently offers repository Agent only. Iterative and Agent remain distinct; neither assessments nor activity verify factual support. Show captured model, mode, scope and question.
- **Sources:** Display repository labels, repository-relative paths and line ranges for retrieved sources; allow users to inspect their text. Iterative answers show each cited evidence source separately and warn when its excerpt may have incomplete lines.

These goals describe the shared experience, not a requirement to reproduce the
mockups pixel for pixel. See each UI guide for its concrete layout, implemented
behavior and platform-specific differences.
