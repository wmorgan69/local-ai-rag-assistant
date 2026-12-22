# UX design references

This page describes shared product-level UX goals and visual proposals. Each UI
can realize them using its native patterns; UI-specific layouts, implementation
status and intentional differences belong in that UI's guide, such as
[Streamlit UX](frontends/streamlit/README.md) and the proposed
[.NET Avalonia desktop UX](frontends/dotnet-avalonia/README.md).

## Shared visual proposals

The [desktop and mobile high-fidelity concept](concepts/hidef-desktop-mobile.png),
[answer-card detail](concepts/hidef-answer-card.png), and
[model-load concept](concepts/hidef-model-load.png) are static, AI-generated
design proposals, not screenshots of a working application. The
[answer-progress concept](concepts/answer-progress.svg) and
[answer-results concept](concepts/answer-results.svg) are additional static
proposals based on Streamlit's phase, timing, answer and source presentation.
The [source diagram concept](concepts/source-diagram-preview.svg) illustrates
the shared source-level preview and collapsed-source indicator.
The answers, source
paths, line numbers, timestamps and status indicators shown are illustrative
and have not been verified against the simulator. Use them as shared visual
references, not as canonical specifications for every UI. The files are grouped
in the shared [concepts](concepts/) folder.

![Desktop and mobile concept showing repository status, a question, an answer, and retrieved sources.](concepts/hidef-desktop-mobile.png)

![Answer-card concept showing metadata, the question, answer text and an uncited-answer warning.](concepts/hidef-answer-card.png)

![Model-load concept showing a load control beside the answer-model selector and allocation status.](concepts/hidef-model-load.png)

![Answer-progress concept showing an active phase, elapsed time, iterative-search activity and Stop action.](concepts/answer-progress.svg)

![Answer-results concept showing answer metadata, timing details and an expandable source excerpt.](concepts/answer-results.svg)

![Source diagram concept showing a collapsed source marked as containing a diagram and an expanded source with its excerpt and preview.](concepts/source-diagram-preview.svg)

## Shared experience goals

- **Header:** Identify the application clearly as Repository Assistant.
- **Repository status:** Show repository selection, index health and skipped-file warnings together, with an explicit refresh action. Build a missing index when an individual repository is selected and show staged progress.
- **Local model status:** List answer models configured by `OLLAMA_MODEL` and `OLLAMA_MODELS`, show each selected model's installed readiness and last-checked Ollama-reported CPU/GPU allocation, and report missing models and connection errors clearly. Provide explicit load and recheck actions. Loading may unload another model, never downloads models, and does not guarantee GPU allocation. Unconfigured installed models are not listed. A model that is not loaded has no current allocation; embeddings use CPU.
- **Question and answer:** Clearly separate the answered question from the answer text and display an uncited-answer warning distinctly. Show an answer grounded in retrieved context, or a clear indication when evidence is insufficient. While answering, provide a cancellation action and explain that cancellation may take time and Ollama does not confirm when inference stops.
- **Timing:** Show the active phase with live elapsed seconds, then repository-check, retrieval, model-response and total timings. A slow model should be distinguishable from a repository check.
- **Search method:** Offer Semantic (default), Keyword, Hybrid and Iterative search with concise trade-off help. Iterative evaluates multiple sources within its four-model-call maximum: up to three planning calls and one evidence-evaluation call. Search details distinguish search targets from answer requirements and show cited/not-cited selections and literal quotations checked against their cited excerpts. Matching text does not verify relevance or factual support. Show the answer's model, method and repository scope in a compact line, followed by the original question.
- **Sources:** Display repository labels, repository-relative paths and line ranges for retrieved sources; allow users to inspect their text. Iterative answers show each cited evidence source separately and warn when its excerpt may have incomplete lines.

These goals describe the shared experience, not a requirement to reproduce the
mockups pixel for pixel. See each UI guide for its concrete layout, implemented
behavior and platform-specific differences.
