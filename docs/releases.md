# Git tags and release notes

This document summarizes published Git tags. A tag identifies a fixed commit;
it does not by itself create a GitHub Release page. The notes below describe
the tagged code, not later changes or proposals.

## v1.1.0

- **Tag created:** 2026-12-22 (UTC)
- **Source:** [v1.1.0 tag](https://github.com/wmorgan69/local-ai-rag-assistant/tree/v1.1.0)
- **Scope:** UI/API separation, local desktop frontend and read-only agent
  harness release candidate.

### Highlights

- Split the Streamlit UI and RAG implementation into authenticated,
  session-owned HTTP API and frontend services with bounded jobs and lifecycle
  controls.
- Added a .NET Avalonia desktop frontend with repository selection, index
  workflows, answer display, source evidence and responsive layouts.
- Added a separate Mermaid renderer and isolated desktop preview paths for
  safe diagram rendering.
- Added an experimental read-only agent harness that chooses bounded search,
  inspect and finish actions through the existing API and shows activity
  without exposing hidden chain-of-thought.
- Expanded local deployment, security, API, frontend, UX and educational
  documentation and recorded demo coverage.

### Limitations

- Real-model answer quality, structured-output compatibility and human
  desktop/mobile evaluation remain limited and environment-dependent.
- Docker Desktop/Docker Engine deployment verification is incomplete on this
  host. Container behavior and model quality still require the documented local
  checks.
- The UI and API still require private, local deployment. Authentication,
  citations and generated answers require human verification.
- The Avalonia frontend is partially implemented and remains subject to the
  [desktop specification](plans/frontends/dotnet-avalonia-desktop-spec.md).

For version-specific setup, security and verification details, see the
[tagged README](https://github.com/wmorgan69/local-ai-rag-assistant/blob/v1.1.0/README.md)
and [tagged deployment guide](https://github.com/wmorgan69/local-ai-rag-assistant/blob/v1.1.0/docs/deployment.md).

## v1.0.0

- **Tag created:** 2026-12-18 (UTC)
- **Commit:** [`7cd122a`](https://github.com/wmorgan69/local-ai-rag-assistant/commit/7cd122ac49f119260ad345859f0911a25c4f45c6)
- **Source:** [v1.0.0 tag](https://github.com/wmorgan69/local-ai-rag-assistant/tree/v1.0.0)
- **Scope:** Initial tagged baseline; no earlier tag for comparison.

### Highlights

- Local Streamlit interface for selecting repositories, checking indexes and
  models, asking questions and inspecting source excerpts and citations.
- Repository scanning, local embeddings and persistent FAISS indexes, with
  incremental reuse of compatible unchanged chunks and explicit refresh.
- Semantic, Keyword, Hybrid and bounded Iterative search modes; local Ollama
  model selection and generation.
- Optional read-only MCP tools over stdio for listing repositories and
  retrieving indexed excerpts. MCP clients choose how to use the evidence.
- Local and managed repository deployment options, optional GPU configuration,
  and opt-in loopback Ollama access for supported local VS Code workflows.
- Educational guides, diagrams, a presentation and recorded demos.

### Limitations

- The Streamlit UI has no authentication and must not be exposed to untrusted
  networks. Answers and citations require human verification.
- MCP does not build indexes, sync repositories or generate answers. A client
  may send retrieved excerpts to a cloud model.
- The MCP HTTP transport and a separate UI-facing RAG API are not included in
  this tag. Real-model quality and deployment behavior vary by model, hardware
  and environment.

For version-specific setup, security and verification details, see the
[tagged README](https://github.com/wmorgan69/local-ai-rag-assistant/blob/v1.0.0/README.md)
and [tagged deployment guide](https://github.com/wmorgan69/local-ai-rag-assistant/blob/v1.0.0/docs/deployment.md).
