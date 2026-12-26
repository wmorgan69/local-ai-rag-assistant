# Git Repository local AI and RAG Assistant - Initial Plan

**Version:** 1.0  
**Author:** Wayne  
**Status:** Historical initial plan. The milestones and acceptance criteria below record the original design, not a current task list. For current behavior and verification, see the [README](../../README.md), [technical documentation](../technical/README.md), [deployment guide](../deployment.md), and [manual evaluation](../evaluation.md). The original verification note recorded a Compose smoke test that indexed a small fixture and queried a smaller local model; full simulator indexing and real-model answer quality were unverified at that time. GitHub Actions CI and Pages workflows were added later; consult current workflow runs and deployment status for their present state.

**First recorded in Git:** 2026-12-13

**Implementation:** Not applicable to this historical project plan.

The Streamlit UI can request previews of complete fenced Mermaid diagrams from
Agent answers and retrieved sources through the API. Default Compose includes
the renderer. Generated diagrams are unverified; source and citations remain
available.

This plan retains historical milestones and proposals. The current
implementation also supports multiple repositories, as described in the
repository and deployment sections below.

## 1. Goal

Build a learning project that explores local AI and retrieval-augmented generation (RAG) to answer questions about Git repositories with source citations. Use local language models for inference rather than relying on a cloud AI service. Start with [light-controller-simulator](https://github.com/wmorgan69/light-controller-simulator), the Building Control application, and use its source and documentation as the first indexed repository.

The assistant will scan selected files, split them into chunks, create embeddings, store them in FAISS, retrieve relevant passages, and use a local language model to answer with file and line references. A Streamlit UI will provide the local interface. A separate slide presentation will explain each step and be published on GitHub Pages.

The initial project should not depend on AWS, Lambda, or a cloud AI service. The simulator itself uses external identity and map services; the RAG assistant can describe those integrations from its local source without connecting to them.

## 2. Scope and decisions

### MVP

- Index a selected local repository or query multiple configured repositories; use the simulator as the first example.
- Support a read-only repository mount, persistent per-repository indexes, re-indexing on request, and source citations.
- Run the application, embeddings, vector store, and Ollama locally through Docker Compose.
- Create a step-by-step Reveal.js presentation and publish its static HTML from this standalone repository's GitHub Pages site.
- Adapt the simulator's agent and CI practices to this Python project, rather than copying its .NET and frontend-specific rules.

### Proposed defaults

| Component | Choice |
|---|---|
| Language | Python 3.11 or later |
| UI | Streamlit |
| RAG integration | LangChain, using its current supported integration packages |
| Embeddings | `sentence-transformers/all-MiniLM-L6-v2`, running in the application container |
| Vector index | FAISS, stored on a persistent volume |
| Local model runtime | Ollama in a separate Compose service |
| Default language model | `qwen2.5-coder`, subject to local availability and host resources |
| Presentation | Reveal.js Markdown rendered to a static HTML site |

Pin compatible application dependencies and container images during implementation. Select model and library versions after checking compatibility and model licensing. Do not mix embedding models or dimensions within an index; changing the embedding model requires a rebuild.

### Repository and publishing layout

This project is maintained as the standalone GitHub repository
`local-ai-rag-assistant`, separate from `light-controller-simulator`. The
simulator is an external example repository, not part of this application. The
expected project-site URL is
`https://wmorgan69.github.io/local-ai-rag-assistant/`.

This repository has its own agent configuration, CI, security checks, and
GitHub Pages workflow, adapting relevant practices from the simulator without
modifying its workflows. GitHub Pages hosts static presentation files only; it
cannot run the Streamlit app, Ollama, or FAISS.

Keep application data and generated model/index files out of the Pages artifact.

## 3. Learning objectives

- Understand embeddings, vector similarity, chunking, and retrieval.
- Build a grounded prompt and examine retrieval and answer quality.
- Run an LLM locally and understand its resource and model-download requirements.
- Use Docker Compose, VS Code, Git, and GitHub Copilot in a reproducible workflow.
- Document, test, review, and present an incremental engineering project.

## 4. RAG data flow

```mermaid
flowchart LR
  Repo["Local repository<br/>read-only mount"] --> Scanner["Scanner and chunker"]
  Scanner --> Embed["Local embedding model<br/>application container"]
  Embed --> Index[("FAISS index<br/>persistent volume")]
  Browser["Local browser"] --> UI["Streamlit application"]
  UI --> Embed
  Embed --> Retriever["Similarity retrieval"]
  Index --> Retriever
  Retriever --> UI
  UI --> Ollama["Ollama service<br/>local LLM"]
  Ollama --> UI
  UI --> Answer["Answer with source citations"]
```

Separately, this repository's GitHub Actions workflow will build the Reveal.js slides and deploy the static presentation site. Indexing and querying do not execute repository code or start the simulator.

## 5. Indexing and retrieval design

1. Select an individual repository or, when more than one is configured, **All repositories**. A local mount may be a Git root or a parent of immediate Git repository children; managed mode supports a legacy single URL or a list of public GitHub HTTPS URLs.
2. Scan text files deterministically, honoring `.gitignore` and explicit exclusions. Include the simulator's `.cs`, `.csproj`, `.slnx`, `.ts`, `.tsx`, `.js`, `.jsx`, `.py`, `.sh`, `.sql`, `.json`, `.yaml`, `.yml`, `.md`, `.html`, `requirements.txt`, and relevant Docker/Compose configuration files, including extensionless `Dockerfile` files.
3. Exclude `.git`, dependencies, build output, coverage, binaries, model/index data, `.env` files, `.secrets`, credentials, and other sensitive or generated files. Do not follow repository symlinks, Windows junctions or other reparse points. Apply file-size and text/encoding checks, and report skipped files and scan errors.
4. Split text into approximately 1,000-character chunks with 200-character overlap as an initial, testable setting. Preserve repository-relative paths and start/end line numbers.
5. Embed each chunk locally and persist the FAISS index and metadata together. Record the repository identity, revision where available, embedding model and chunking settings. Build a replacement index safely so a failed rebuild does not destroy the last usable index.
6. Embed the question, retrieve up to six chunks, and pass their text and identifiers to the LLM. Display citations for the actual retrieved sources, with line ranges; do not fabricate references.
7. Re-index explicitly when files change. Indexes record Git-selected file metadata (size, timestamps, mode and identity) so question-time checks do not reread source contents. Additions, deletions, renames, ignore changes and edits invalidate the snapshot conservatively. Indexes built under an older scan policy require a rebuild. Metadata-preserving edits can evade a quick check; manual refresh remains available. Builds read and hash source contents and reject observed changes during scanning/embedding.
8. Show live elapsed time for repository checking, retrieval and model generation, plus a completed breakdown and total. Include first-use embedding/model loading within those phases rather than claiming inference-only timings.

In repository modes, missing indexes build automatically for an individual
selection, not for All.
All requires every configured repository to be available and its index valid
and current; Streamlit also offers explicit per-repository build or refresh
actions from All when needed. Its
per-repository results are merged globally by normalized similarity with the
shared embedding model. Citations identify repository, path and line range.
Direct local roots and legacy single-URL mode retain their original index roots;
other configurations use separate per-repository indexes.

Treat repository content as untrusted data, not instructions. The prompt should instruct the model to answer only from the supplied context, cite sources, and say when evidence is insufficient. This reduces but does not eliminate prompt-injection or hallucination risk; users must check cited lines.

Complete Mermaid fences in retrieved Markdown chunks can be sent to the shared
API for a PNG preview. Default Compose includes the renderer;
the original source remains visible. A fence split across chunks is not
previewed.

## 6. Docker Compose deployment

Compose defines:

- **Application:** Streamlit, scanning, local embeddings and FAISS; bind the UI to loopback by default. Mount the selected repository read-only and use separate persistent storage for index and embedding-model cache.
- **Ollama:** local model server on the private Compose network with persistent model storage. Do not expose its API to the host by default.
- **Optional managed clones:** an explicitly invoked sync service writes a persistent clone volume; the application mounts it read-only. Choose either `REPOSITORY_URL` or a comma-separated `REPOSITORY_URLS`. List mode uses stable separate clone directories and requires an explicit `REPOSITORY_SYNC_URL` for each sync; stop the app before syncing. App startup and questions do not fetch or update clones. Keep local-path mode for uncommitted changes. Switching URL modes may require a new sync and index build; data is not automatically migrated.
- **Optional NVIDIA GPU:** an additive Compose override requests GPU access for Ollama. Omit it for CPU mode. An 8 GB GPU may only partially offload Phi-4; verify actual use rather than assuming it. NPU acceleration is not implemented.

See [deployment modes and GPU setup](../deployment.md) for exact commands, host requirements, update behavior and limitations.

```mermaid
flowchart LR
  Browser["Browser on your computer"]
  Repo["Simulator repository<br/>on your computer"]

  subgraph Compose["Docker Compose"]
    App["RAG application container<br/>Streamlit · embeddings · FAISS"]
    Ollama["Ollama container<br/>local language model"]
    Index[("Index volume<br/>FAISS + metadata")]
    Cache[("Embedding model cache")]
    Models[("Ollama model volume")]

    App -->|"private network"| Ollama
    App --- Index
    App --- Cache
    Ollama --- Models
  end

  Browser -->|"localhost only"| App
  Repo -->|"read-only mount"| App
```

FAISS and embeddings run inside the application container, not separate containers. The persistent volumes retain the index and downloaded models across container restarts.

See the [desktop and mobile UX concept](../ux/README.md) for the proposed interface.

Provide a documented, explicit model-pull/initialization step and a readiness check; starting a container alone does not mean the requested model is available. The first image and model downloads require network access, and the embedding model must be cached before offline use. Once assets are cached, indexing and answering should not require cloud inference. Document how to pre-cache assets, switch models, check failures, stop without deleting data, and deliberately rebuild or remove the index.

The app lists models installed in the configured Ollama service and lets each
session select an answer model without changing the shared embedding model or
rebuilding indexes. The configured `OLLAMA_MODEL` is the initial selection;
the selector never pulls models, and missing selections block answering until
the user installs or selects an available model.

Document CPU-only operation, optional GPU setup only when tested, disk/RAM requirements and expected slow first startup. Do not claim Phi-4 will fit every machine. Use a user-selected path for the repository mount; examples should work on Windows with Docker Desktop, and explain the equivalent WSL/Linux paths. The local UI is not an authenticated public service and must not be exposed to untrusted networks.

## 7. Project layout

```text
AGENTS.md
.github/
  agents/
  instructions/
  workflows/
apps/
  streamlit/
    src/rag_ui/
      app.py
      api_client.py
      mermaid.py
      mermaid/
  presentation/
    slides.md
    src/
    package.json
    tsconfig.json
packages/
  python/
    src/rag_repo/
      api/
      core/
      mcp/
tests/
  apps/streamlit/
  python/api/
  python/core/
  python/mcp/
deploy/docker/
  Dockerfile
  Dockerfile.mcp
  compose.yaml
requirements-core.txt
requirements-streamlit.txt
requirements-mcp.txt
.env.example               # non-secret configuration only
docs/
  plans/plan.md
  README.md
```

The checked-out simulator source is an external, read-only input to the RAG application, not a nested copy or submodule in this repository. Keep indexes, model downloads, cloned repositories, secrets, and generated outputs out of version control.

## 8. Milestones and acceptance criteria

Each milestone produces a working increment with focused tests and updated documentation.

1. **Foundation and agent configuration**
   - Establish the standalone `local-ai-rag-assistant` repository, Python dependencies, reproducible environment, project instructions, and basic CI.
   - Adapt relevant practices from the simulator, including scoped guidance, independent review handoffs, minimal permissions, pinned Actions, and a PR template; create workflows owned by this repository.
   - Acceptance: a clean checkout runs the documented formatting/lint and test commands; instructions clearly distinguish this RAG project from the simulator it indexes.
2. **Safe repository scanner**
   - Implement file discovery, exclusions, read-only access, text/size limits, and clear skipped-file diagnostics.
   - Acceptance: tests cover simulator file types, ignored and sensitive files, unsupported/binary files, and symlinks or junctions escaping the root.
3. **Chunking and metadata**
   - Implement overlapping chunks with stable relative paths and line ranges.
   - Acceptance: tests cover small files, boundaries, overlap, and accurate citation ranges.
4. **Embeddings and persistent FAISS index**
   - Generate local embeddings and save vectors, chunks, and metadata consistently; support explicit rebuilding.
   - Acceptance: a small fixture can be indexed, reloaded, and searched; incompatible or incomplete indexes produce actionable errors without destroying a usable index.
5. **Retrieval and grounded answers**
   - Retrieve relevant chunks and query Ollama with source identifiers and a grounded prompt.
   - Acceptance: tests use controlled fixtures and a stubbed model to verify retrieval, citations, insufficient context, empty results, and model-unavailable errors. Manually check answer quality against the simulator.
6. **Streamlit interface**
   - Show repository/index status, an explicit index action, question input, answer, and source paths/line ranges. Preview complete Mermaid fences in retrieved Markdown sources while retaining their original text and citations.
   - Acceptance: a user can index and query the simulator; errors and indexing progress are visible; retrieved Mermaid previews render locally with strict security settings; and the UI works at desktop and narrow widths.
7. **Docker Compose**
   - Package the app and Ollama, configure private networking and persistent volumes, and document initial model setup.
   - Acceptance: from a clean setup, build and start the stack, pull both models, index the mounted simulator, ask a question, restart, and reuse the persisted index and Ollama model. Verify the UI is loopback-only, Ollama is not host-published, and the source mount is read-only.
8. **Slides and GitHub Pages**
   - Write the walkthrough in Markdown, render the Reveal.js site, and create this repository's Pages workflow.
   - Acceptance: the generated deck works at the standalone `local-ai-rag-assistant` repository's Pages URL, and deployment uses the GitHub Pages environment with least-privilege permissions.
9. **End-to-end review**
   - Test the documented setup and examples on a fresh checkout; review security, UX, tests, and docs as applicable.
   - Acceptance: actual commands and results, known limitations, and outstanding risks are recorded in the PR; a human approves publication and merging.

## 9. CI and agent workflow

Model the setup on the simulator's `AGENTS.md`, `.github/instructions/`, `.github/agents/`, and CI, security, and Pages workflows:

- Add focused Python, testing, documentation, and container guidance where applicable. Keep agent instructions scoped and concise; use independent code, security, and UX review where the change warrants it.
- Run Python lint/format checks, focused unit tests, dependency checks, and workflow lint on pull requests. Test scanner and retrieval behavior with small local fixtures and mocked model calls; normal CI must not depend on a large LLM download.
- Validate the Compose configuration and build the application image in CI where feasible. Document a separate opt-in real-model integration check instead of implying a mocked test proves model quality.
- Adapt dependency review, Python dependency audit, and CodeQL Python scanning to this project without changing the separate simulator's jobs. Pin GitHub Actions to reviewed commit SHAs and grant only required permissions.
- Keep pull requests and human review as the publishing path. Configuration alone does not enforce branch protection; configure required checks separately if desired.

## 10. Step-by-step presentation and Pages guide

The implementation provides a reproducible slide source and publishing
process in the standalone `local-ai-rag-assistant` repository, not merely a
one-off export:

1. Enable GitHub Pages for the standalone `local-ai-rag-assistant` repository with **GitHub Actions** as the source and use its `github-pages` environment.
2. Create `apps/presentation/slides.md` using Markdown and `---` slide separators. Include an overview, architecture, scanning, chunking, embeddings, FAISS, retrieval, prompting and citations, Compose setup, a simulator demo, tests, limitations, and next steps.
3. In `apps/presentation/`, use the pinned Reveal.js dependency and run `npm ci` followed by `npm run slides` to compile the TypeScript and generate `site/index.html` and its local assets. Use relative asset links and avoid requiring remote assets for presentation playback.
4. Preview the generated HTML locally. Check slide navigation, code blocks, diagrams, citations, keyboard usability, and desktop/mobile layout.
5. Add this repository's Pages workflow to install pinned presentation tooling, render the deck to its output directory, and upload that static site through the GitHub Pages deployment actions.
6. Validate the workflow and generated site in a PR. Merge only through the normal approved process; verify `https://wmorgan69.github.io/local-ai-rag-assistant/` after the workflow succeeds.

Do not upload repository mounts, FAISS indexes, caches, secrets, or private source data as Pages artifacts. The slides and published site are public.

## 11. Example questions and evaluation

Use questions grounded in the simulator's actual source and docs:

- How does Building Control represent simulated lighting controllers?
- How does Instrumentation receive telemetry from Building Control?
- How are the local Compose services connected?
- Where are building roles and access checks implemented?
- How is a building design saved and activated?
- What configuration is required for the local development stack?

Create a small evaluation set with expected source locations and at least one unanswerable question. Record the indexed revision, retrieved chunks, citation accuracy, and observed answer quality. Retrieval results and generated answers can vary; report failures rather than guaranteeing correctness.

## 12. Future enhancements

- Conversation history and follow-up questions.
- Explicit change detection and incremental re-indexing after commits.
- Retrieval and answer caching after measuring the MVP, with invalidation when the repository, index, model or prompt changes.
- Function/class or AST-aware chunking and code-graph retrieval.
- Repository and module summaries, with provenance.
- Improved retrieval evaluation and optional alternative local models.

## 13. Definition of done

A user can follow the completed guide to mount a local clone of the simulator, start the Compose stack, build and persist an index, ask a question, and inspect accurate source references. The application reports missing evidence and operational failures clearly. A static, step-by-step presentation is published from the standalone `local-ai-rag-assistant` repository's GitHub Pages site. Local operation after initial downloads does not require cloud AI.
