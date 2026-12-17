# UX design references

The [desktop and mobile high-fidelity concept](hidef-desktop-mobile.png),
[answer-card detail](hidef-answer-card.png), and
[model-load concept](hidef-model-load.png) are static, AI-generated design
proposals, not screenshots of a working application. The answers, source paths,
line numbers, timestamps and status indicators shown are illustrative and have
not been verified against the simulator.

![Desktop and mobile concept showing repository status, a question, an answer, and retrieved sources.](hidef-desktop-mobile.png)

![Answer-card concept showing metadata, the question, answer text and an uncited-answer warning.](hidef-answer-card.png)

![Model-load concept showing a load control beside the answer-model selector and allocation status.](hidef-model-load.png)

## Intended experience

- **Header:** Identify the application as Repository Assistant above the sidebar and main content.
- **Repository status:** Show repository selection, index health and skipped-file warnings together; place index details and the explicit refresh action below the model controls. Build a missing index when an individual repository is selected and show staged progress.
- **Local model status:** List answer models configured by `OLLAMA_MODEL` and `OLLAMA_MODELS`, show each selected model's installed readiness and last-checked Ollama-reported CPU/GPU allocation, and report missing models and connection errors clearly. An explicit load control beside the selector loads the selected installed model; on narrow screens it appears below with a visible label. Recheck only refreshes status. Loading may unload another model, never downloads models, and does not guarantee GPU allocation. Unconfigured installed models are not listed. A model that is not loaded has no current allocation; embeddings use CPU.
- **Question and answer:** Use a compact multiline question input with an adjacent Ask button on wide screens and a stacked layout on narrow screens. While answering, replace Ask with Stop and explain that cancellation may take time and Ollama does not confirm when inference stops. Keep Streamlit's own Stop available for indexing. Separate the answered question from the answer text and display an uncited-answer warning distinctly. Show an answer grounded in retrieved context, or a clear indication when evidence is insufficient.
- **Timing:** Show the active phase with live elapsed seconds, then repository-check, retrieval, model-response and total timings. A slow model should be distinguishable from a repository check.
- **Search method:** Offer Semantic (default), Keyword, Hybrid and Iterative controls between Model and Index, with concise trade-off help. Keep the selection across reruns. Iterative evaluates multiple sources within its four-model-call maximum: up to three planning calls and one evidence-evaluation call. Search details distinguish search targets from answer requirements and show cited/not-cited selections and literal quotations checked against their cited excerpts. Quotations are wrapped for narrow screens. Matching text does not verify relevance or factual support. Show the answer's model, method and repository scope in a compact line, followed by the original question.
- **Sources:** Display repository labels, repository-relative paths and line ranges for retrieved sources; allow users to inspect their text. Iterative answers show each cited evidence source separately and warn when its excerpt may have incomplete lines.
- **Responsive layout:** Use a sidebar and the available main-content width on wide screens, and a stacked layout on narrow screens.

The implementation supports a read-only local Git root or a parent containing
immediate Git repository children, as well as explicitly synced managed
GitHub clones. The selector is disabled for one repository; with multiple
repositories it also offers **All repositories**. All does not build indexes:
every configured repository must be available and have a valid, current index
before answering. Select each repository to build its missing index or refresh
it as needed. Results across repositories are merged globally by normalized
similarity using the shared embedding model. Managed clone updates are explicit
commands, never automatic background fetches; stop the app before syncing.
The app includes an installed-model selector, readiness status, explicit load
and recheck actions as described in [deployment configuration](../deployment.md).
The pictured layout remains a static design concept rather than a screenshot of
the implementation. Configuration and available controls follow the
[project plan](../plans/plan.md).

## Implemented operational states

The app presents initial setup, model unavailable, index missing, indexing
progress, stale index, no results and operational errors. The concept image
does not show real status, source content or answers.
