# Streamlit UX

Streamlit remains the presentation frontend. It connects to the private local
HTTP API with server-side credentials; it does not open browser-to-API
connections or execute repository RAG workflows itself.

The [shared UX goals and visual proposals](../../README.md) are product-level
references, not pixel-perfect requirements. This page documents Streamlit's
concrete presentation and implemented behavior. For cross-frontend comparison,
see the [Streamlit behavior baseline](../../../plans/frontends/streamlit-behavior-baseline.md).

## Implemented experience

- Selection-only repository control, availability, index state and explicit
  refresh actions. The selector is disabled while an index build or queued
  refresh is active. If global index status is unavailable, Agent's context
  selector remains available so the user can explicitly choose No repository;
  repository-scoped Ask remains disabled until status is confirmed.
- One compact main-pane index-build notice, with detailed progress in the
  sidebar, including builds started in another session.
- Configured-model readiness, recheck and explicit load controls.
- Ask preloads an installed, unloaded model within its answer job. Show
  **Loading model** with elapsed time and an indeterminate spinner, keep Stop
  available, then answer the captured question without another click. A fresh
  backend check, not the sidebar's last-observed allocation, decides whether to
  preload. Failures retain the question; missing models are not downloaded.
- Semantic, Keyword, Hybrid, Iterative and experimental Agent modes,
  with an Agent context control for no repository, one repository or All.
  The repository-free option is labeled **Agent scope: No repository**;
  its internal scope identifier is not displayed.
- Mode-specific example prompts that replace the question draft for editing
  without submitting it; repository-free Agent uses general examples and
  scoped Agent uses repository examples.
- Cooperative answer and index cancellation with bounded progress states.
- Grounded answer text, original-question attribution, source IDs and
  repository-relative line provenance.
- Agent retains its repository-free default, labeled unverified and not
  repository-grounded. Selecting one or All available repositories with current
  index enables bounded search/inspection and evidence-associated validated
  display actions. Selected context does not imply index readiness. Generated code is displayed as
  text, never executed or saved.
- In Agent with no repository, repository discovery is not repeated on every
  rerun. Use **Refresh repository list** to retry discovery or find newly
  configured repositories; owned index jobs and queued refreshes continue
  polling independently. Repository-backed previous answers are labeled with
  unconfirmed freshness while repository status has not been refreshed.
- Agent Mermaid diagrams are previewed in isolation alongside
  their source; expandable repository excerpts have inline previews.
  Collapsed source headers identify diagrams and indicate when the shared
  preview limit is reached.
- Narrow-screen stacking and wide-screen sidebar/content layout.
- A compact slate/teal chat presentation with readable user/assistant turns,
  visible focus indicators and a bottom-pinned composer. The send/stop button
  displays only its icon; its text remains available to assistive technology,
  with the existing tooltip describing the action and Ctrl+Enter applying only
  to Ask.

## Streamlit-specific presentation

- Render chronological question/answer turns for all modes, retaining the latest
  20 terminal turns with a visible removal notice. Keep captured attribution,
  sources, activity, previews and timings attached to their turn.
- Place a compact **Chat** title and the existing **New chat** action in one
  header above the transcript. Keep its action disabled during answer or index
  operations and preserve the currently selected controls when clearing.
- Keep the composer bottom-pinned with scrollable expanded content. **New chat**
  clears the transcript and draft, not selected controls, indexes or models;
  disable it during an answer or index operation.
- History exists only in the Streamlit session. Earlier turns are not sent to
  the model as conversation memory.
- Use slate surfaces and teal accents to visually separate the conversation,
  answer cards and composer without changing readiness, warnings, citations or
  sidebar controls. Keep the content width constrained on wide screens; stack
  the composer model and example controls on narrow screens.

- On wide screens, use the sidebar and available main-content width; on narrow
  screens, stack the content.
- Keep the sidebar header fixed above the controls; their scrollbar starts
  below the header at the sidebar's right edge.
- Place the question input beside Ask on wide screens and stack them on narrow
  screens.
- Ctrl+Enter submits the current question from anywhere in the app when Ask is
  enabled; it does not activate Stop during an answer.
- Place **Example prompts** near the question input; disable its choices while
  an answer is active or cancelling. Switching modes does not replace the draft.
- Keep mode, context, model status/load controls and index in the sidebar.
  Agent context is no repository, one repository or All; other modes use the
  context control for repository selection. Place the single **Answer model**
  selector below the question in the pinned composer on wide and narrow screens.
- While answering, replace Ask with Stop and explain that cancellation may
  take time and Ollama does not confirm when inference stops. Keep Streamlit's
  own Stop available for indexing.
- Keep the selected mode across reruns. Captured previous results retain their
  submitted mode, context/repository, model and index attribution when controls
  change. Wrap displayed quotations for narrow screens.

## Supported scope and operational states

The app supports a read-only local Git root or a parent containing immediate
Git repository children, as well as explicitly synced managed GitHub clones.
The selector is selection-only, is disabled for one repository, and is locked
while an index build or queued refresh is active; with multiple repositories it
also offers **All repositories**. Every configured repository must be available
and have a valid, current index before answering in All. All does not start
builds automatically; its repository groups offer explicit actions to build or
refresh affected indexes without changing the selection.
Results across repositories are merged globally by normalized similarity using
the shared embedding model. Managed clone updates are explicit commands, never
automatic background fetches; stop the app before syncing. The app includes an
installed-model selector, readiness status, explicit load and recheck actions
as described in [deployment configuration](../../../deployment.md).

The app presents initial setup, model unavailable, index missing, indexing
progress, stale index, no results and operational errors. The shared concept
images do not show verified status, source content or answers. Configuration
and available controls follow the [project plan](../../../plans/plan.md).

While an index is building, the main pane shows a compact indexing or
cancellation notice rather than a duplicate progress bar. The sidebar shows
detailed progress, including when another session owns the build; only the
owning session can cancel it. The repository selector is locked until the
build finishes. While a selected repository's first index is building,
repository modes show the indexing notice instead of the question input;
repository-free Agent remains available, while scoped Agent requires its
selected repository's current index. When another build occupies the slot,
repository modes show a waiting state; cancellation for a session's own build
remains in the sidebar. The question input returns when the index is ready,
and initial-build failures are shown in the main area.

Index builds that race the global slot wait and retry when it becomes free.
The UI shows and lets the owning session cancel a queued refresh, keeps the
queued and active build controls visible across repository selection changes,
and disables Ask for repository modes during the build or queued refresh. Idle status polling
detects cross-session build activity, published-generation changes and
repository-scope changes. A refresh waits for the current session's answer;
queued failures remain labeled if the user switches repositories until
dismissed, and displayed answers from superseded generations or repository
scopes are marked as earlier. In Agent with no repository, the repository
selector uses the last discovered list until **Refresh repository list** is
used; a repository-backed previous answer is marked as freshness-unconfirmed
instead of being compared with cached status. Owned index-job progress and
queued refresh handling continue without making synchronous repository
discovery a prerequisite for repository-free Agent questions.
Agent with no repository retains its no-index behavior. When one or All repositories
are selected, the API requires the complete scope to be discovered, available
and current. Missing/stale retrieval never silently becomes a general answer. Search,
inspection and validated display actions share the same bounded harness
budgets, with up to six distinct sources retained across display and final
answer evidence. If the model reports insufficient evidence after displaying
content, the attempt fails with labeled partial output rather than dropping
the provenance. The submitted mode, context/repository, model and index
generation remain attached to displayed results when controls later change.
Other busy, stale, unavailable or expired operations show an actionable error
instead of substituting another scope or model.
