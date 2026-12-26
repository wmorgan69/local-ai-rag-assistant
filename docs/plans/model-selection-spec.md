# Answer-model selection specification

**Status:** Implemented. Automated UI tests exercise model discovery,
selection, readiness failures, generation attribution and index reuse. Real
Ollama model compatibility and desktop/mobile visual behavior have not been
verified.

**First recorded in Git:** 2026-12-13

**Implementation:** Already recorded as implemented by 2026-12-13.

## Goal

Let users choose an installed local Ollama model for generating answers
without rebuilding repository indexes. Set `OLLAMA_MODEL=mimo-v2.6:9b-q4_K_M` as the
default and preserve the existing grounded-answer and citation workflow.
Actual speed and answer quality depend on the hardware and workload; benchmark
them rather than assuming a speedup.

Possible candidates include Phi-4, `mimo-v2.6:9b-q4_K_M` and Qwen2.5-Coder
(`qwen2.5-coder`), but these examples have not been verified against a live
Ollama service. Check exact tags, compatibility and resource requirements
before recommending or documenting additional model-specific commands. The
selector is not restricted to these examples.

## User experience

- Add an **Answer model** dropdown to the existing sidebar model section. List
  unique names configured by `OLLAMA_MODEL` and `OLLAMA_MODELS`; use the
  configured Ollama service to report whether each choice is installed. Do not
  download or pull models automatically.
- Initially select the model configured by `OLLAMA_MODEL`, defaulting to
  `mimo-v2.6:9b-q4_K_M` when unset. Treat an untagged name and its `:latest` form as
  equivalent when matching the configured default to an installed model.
- If the configured or selected model is missing, show it as unavailable,
  explain how to install it or select another installed model, and disable
  **Ask** until a valid model is selected. Do not silently select a replacement.
- Keep the selected model across Streamlit reruns within the user's session.
  **Recheck model** refreshes the installed-model list and readiness; if a
  selected model has disappeared, report it rather than changing the selection.
  Report an unreachable Ollama service or invalid model-list response clearly.
- Provide an explicit **Load model** control beside the selector, disabled for
  unavailable models. Loading requests the selected installed model without
  downloading it, reports progress and errors, and refreshes the displayed
  allocation. Selecting or rechecking a model does not load it. Loading may
  unload another model and does not guarantee GPU allocation; Ollama may later
  unload it. After a timeout, the request may still complete.
- **Ask** checks the selected model's current allocation on the backend. If an
  installed model is not loaded, the same answer job loads it before answering
  the captured question. Streamlit shows **Loading model** with elapsed time
  and an indeterminate spinner; **Stop** cancels that answer job. A running
  model skips this preload. Allocation-check or load failures are reported and
  leave the question available for retry. This never downloads a missing model.
- Capture the selection when a question is submitted and show that model with
  the resulting answer, even if the dropdown changes later. Keep the existing
  repository scope, question, timing breakdown and source cards. Use clear
  labels and usable controls on desktop and mobile.

## Model and index contract

The answer model generates text from retrieved excerpts; it does not create
their embeddings. The existing `EMBEDDING_MODEL` creates and queries the FAISS
index and remains configured separately. All answer models use the same
compatible repository index and retrieval pipeline.

- Changing the answer model must not build, refresh, replace or invalidate an
  index. Existing persisted indexes remain reusable across model selections
  and application restarts.
- Preserve current index readiness and freshness rules: a missing index may be
  built for an individual repository, stale indexes require refresh, and **All
  repositories** requires every index to be valid and current.
- Preserve source selection, grounded prompts and citation behavior. Answer
  quality, latency and resource usage can differ between models; the dropdown
  does not guarantee equivalent results or that a model fits the host.
- Send the selected model explicitly with each generation request rather than
  changing process-wide configuration. Keep each session's choice independent.
  If a model becomes unavailable after selection or generation fails, show the
  error; do not retry with a different model or display a success-shaped result.

Model-specific indexes are unnecessary for this feature. If embedding-model
selection is proposed later, it needs a separate design for identifying and
reusing compatible per-repository indexes, validating embedding and chunking
settings, handling stale data and storage limits, and migrating existing
indexes. Never mix embeddings from different models in one index.

## Setup and safety

Continue using the private Ollama service and persistent model volume. Document
explicit model installation and readiness checks; listing a name in
configuration must not imply it is installed. The startup helper is an
explicit setup step that checks and downloads configured missing models; the
answer-model selector itself does not download models. Downloading a model can require
network access and significant disk space, and inference can require substantial
memory. Do not expose Ollama publicly or execute repository content.

For example, the project's configuration file is named `.env` (not `env.ini`):

```dotenv
OLLAMA_MODEL=mimo-v2.6:9b-q4_K_M
OLLAMA_MODELS=phi4,llama3.2:3b
```

The helper checks the answer model and each comma-separated additional model,
pulling missing models with progress. `OLLAMA_MODELS` prepares additional models and adds them to the selector.
Unconfigured models installed in Ollama are not listed. The `:latest` alias
match is implemented when checking whether a configured model is installed. Local
deployment, actual tags and performance have not been verified.

The [search modes specification](search-modes-spec.md) is a separate proposal.
When iterative search is used, it receives the submitted answer-model selection
for planning and final generation calls and retains its bounded retrieval and
error-handling requirements.

## Verification and acceptance

- Test the configured default, explicit selection and correct model passed to
  generation, including untagged `:latest` matching.
- Test missing and removed models, an empty list, unreachable Ollama, malformed
  responses and generation errors. Rechecking must refresh status without
  silently changing the selected model or falling back.
- Test that an answer retains its original model attribution after selection
  changes and that session selections do not affect one another.
- Test that switching answer models reuses existing indexes without building or
  refreshing them, while missing, stale and multi-repository index behavior
  remains unchanged.
- Automated Streamlit UI tests cover the selector, status, errors and answer
  attribution. Responsive desktop/mobile browser inspection and real model
  tags/deployment combinations remain unverified; do not assume compatibility.

## Out of scope

Selecting embedding models, model-specific indexes, automatic model downloads,
remote model providers, changing retrieval modes and automatic model fallback
are not part of this proposal.
