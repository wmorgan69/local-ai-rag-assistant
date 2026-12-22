# Streamlit UX

Streamlit remains the presentation frontend. It connects to the private local
HTTP API with server-side credentials; it does not open browser-to-API
connections or execute repository RAG workflows itself.

The [shared UX goals and visual proposals](../../README.md) are product-level
references, not pixel-perfect requirements. This page documents Streamlit's
concrete presentation and implemented behavior. For cross-frontend comparison,
see the [Streamlit behavior baseline](../../../plans/frontends/streamlit-behavior-baseline.md).

## Implemented experience

- Repository selection, availability, index state and explicit refresh actions.
- Configured-model readiness, recheck and explicit load controls.
- Semantic, Keyword, Hybrid and Iterative search.
- Cooperative answer and index cancellation with bounded progress states.
- Grounded answer text, original-question attribution, source IDs and
  repository-relative line provenance.
- Expandable source excerpts with inline Mermaid previews; collapsed source
  headers identify diagrams and indicate when the preview limit is reached.
- Narrow-screen stacking and wide-screen sidebar/content layout.

## Streamlit-specific presentation

- On wide screens, use the sidebar and available main-content width; on narrow
  screens, stack the content.
- Place the question input beside Ask on wide screens and stack them on narrow
  screens.
- Place the model-load control beside the model selector on wide screens and
  below it with a visible label on narrow screens.
- While answering, replace Ask with Stop and explain that cancellation may
  take time and Ollama does not confirm when inference stops. Keep Streamlit's
  own Stop available for indexing.
- Keep the selected search method across reruns and place its controls between
  Model and Index. Wrap displayed quotations for narrow screens.

## Supported scope and operational states

The app supports a read-only local Git root or a parent containing immediate
Git repository children, as well as explicitly synced managed GitHub clones.
The selector is disabled for one repository; with multiple repositories it
also offers **All repositories**. All does not build indexes: every configured
repository must be available and have a valid, current index before answering.
Select each repository to build its missing index or refresh it as needed.
Results across repositories are merged globally by normalized similarity using
the shared embedding model. Managed clone updates are explicit commands, never
automatic background fetches; stop the app before syncing. The app includes an
installed-model selector, readiness status, explicit load and recheck actions
as described in [deployment configuration](../../../deployment.md).

The app presents initial setup, model unavailable, index missing, indexing
progress, stale index, no results and operational errors. The shared concept
images do not show verified status, source content or answers. Configuration
and available controls follow the [project plan](../../../plans/plan.md).

While a selected repository's first index is building, the main area shows the
current phase and its reported progress instead of the question form. When
another build occupies the slot, it shows a waiting state; cancellation for a
session's own build remains in the sidebar. The question form returns when
the index is ready, and initial-build failures are shown in the main area.

Index builds that race the global slot wait and retry when it becomes free.
The UI shows and lets the owning session cancel a queued refresh, keeps the
queued and active build controls visible across repository selection changes,
and disables Ask during the build or queued refresh. Idle status polling
detects cross-session build activity, published-generation changes and
repository-scope changes. A refresh waits for the current session's answer;
queued failures remain labeled if the user switches repositories, and displayed
answers from superseded generations or repository scopes are marked as earlier.
Other busy, stale, unavailable or expired operations show an actionable error
instead of substituting another scope or model.
