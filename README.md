# Git Repository local AI and RAG Assistant with MCP

Ask questions about Git repositories using local AI and retrieval-augmented generation (RAG).

> Local development tool, not a public service. The UI has no authentication and must not be exposed to untrusted networks. Answers and citations require human verification.

## Purpose

This learning project explores local AI and retrieval-augmented generation
(RAG) to make one or more Git repositories searchable and provide answers
grounded in source citations. It demonstrates how local language models work
with safe repository scanning, chunking, local embeddings, persistent indexing,
and local Docker-based operation without relying on a cloud AI service for
inference. Repositories are mounted read-only and their code is never
executed. The first example repository is
[light-controller-simulator](https://github.com/wmorgan69/light-controller-simulator).

## Why

Code and documentation are spread across files, making unfamiliar repositories
hard to explore. Retrieving relevant excerpts gives a model repository-specific
context instead of relying on its training alone, while source citations let
you inspect the evidence. The default Streamlit/Ollama workflow keeps search
and answer generation local.

## How it works

1. **Scan and hash:** Read supported repository files without executing code,
   apply safety exclusions, and calculate content hashes for incremental indexing.
2. **Chunk and index:** Split text into source-linked chunks, create local
   embeddings, and persist a FAISS index, reusing compatible unchanged vectors.
3. **Retrieve evidence:** Search the current index for excerpts relevant to a
   question, retaining repository paths and source line ranges.
4. **Answer or hand off:** Generate a cited answer through local Ollama in
   Streamlit, or return excerpts through read-only MCP tools for a client to use.
   MCP clients control answer generation and may send excerpts to cloud models.

See [How RAG works](docs/technical/how-rag-works.md) for the detailed flow and
limitations. Answers and citations still require human verification.

![How repository RAG works](docs/diagrams/rag-flow.svg)

## Explore the project

**[View presentation](https://wmorgan69.github.io/local-ai-rag-assistant/)** |
**[Open demo page](https://wmorgan69.github.io/local-ai-rag-assistant/videos/demo.html)**

The presentation and search modes demo contain no index or model data.

## Documentation

- [Documentation index](docs/README.md)
- [Original project plan](docs/plans/plan.md) (historical)
- Specifications:
  - [Incremental index refresh](docs/plans/incremental-indexing-spec.md) (implemented; benchmark pending)
  - [MCP integration](docs/plans/mcp-integration-spec.md) (implemented; deployment/client validation completed)
  - [MCP HTTP transport](docs/plans/mcp-http-transport-spec.md) (proposed)
  - [Recorded demos and MCP showcase runner](docs/videos/demo.html)
  - [Answer-model selection specification](docs/plans/model-selection-spec.md)
  - [Search modes specification](docs/plans/search-modes-spec.md)
- [UX concept](docs/ux/README.md)

## Technology highlights

| Technology | How it is used |
|---|---|
| **Python 3.11** | Core application, repository scanning, indexing and retrieval |
| **Streamlit** | Local browser interface for repository selection, search and answers |
| **LangChain integrations** | Connects Hugging Face embeddings and Ollama models to the RAG pipeline |
| **Sentence Transformers** | Generates local text embeddings with `all-MiniLM-L6-v2` |
| **FAISS** | Stores and searches the persistent vector index |
| **Ollama** | Runs local answer models, including `mimo-v2.6:9b` by default |
| **Docker Compose** | Runs the application and Ollama privately on the local machine |
| **Mermaid** | Renders complete retrieved diagrams locally in the Streamlit UI |
| **Reveal.js** | Builds the slide presentation published through GitHub Pages |
| **Git and GitHub Actions** | Enables repository inputs and automated workflow validation |
| **pytest, coverage and Ruff** | Provide tests, coverage checks and Python linting and formatting |

## Development and runtime tools

- [Visual Studio Code](https://code.visualstudio.com/) — editor and optional MCP client.
- [Podman Desktop](https://podman-desktop.io/) or [Docker Desktop](https://www.docker.com/products/docker-desktop/) — choose one container engine to run the application.
- [Git](https://git-scm.com/) — clone this project and work with repositories.
- [Python](https://www.python.org/downloads/) — Python 3.11 for development and tests.

## Prerequisites

- See [container installation](deploy/readme-docker.md) for Linux, macOS and Windows engine setup and opt-in Podman NVIDIA provisioning.
- Docker Desktop, another Docker engine with Compose, or Podman with a Docker Compose provider, and a local repository or a public HTTPS Git URL.
- Enough disk space for container images, a persistent FAISS index and local models. Model resource requirements and performance vary by model and hardware.
- Internet access for the initial image, Python package and model downloads. CPU inference is the default; optional NVIDIA acceleration requires a GPU-capable Docker engine.

## Deployment

See the [deployment guide](docs/deployment.md) for configuration, repository
sync, startup and model setup. For Windows engine installation, see the
[container installation guide](deploy/readme-docker.md).

![Local Docker Compose architecture](docs/diagrams/docker-compose.svg)

## Operation

Open `http://localhost:8501` after starting the stack.

### Repositories and indexes

- Select a repository in the sidebar. A missing index is built automatically
  for an individual selection.
- Use **All repositories** to search only when every repository has a valid,
  current index. All does not build indexes.
- Use **Build / refresh index** after repository or scan-content changes.
  Refreshes reuse unchanged text vectors when they remain compatible.
- Managed Git repositories require an explicit sync before startup. The app
  does not fetch repositories when it starts or answers questions.

**Hashing and incremental indexing:** Builds and refreshes store SHA-256 hashes
of eligible file contents in a per-file manifest and combine those hashes with
file paths into a repository content fingerprint. This identifies unchanged
files; compatible embedding vectors are reused when chunk text matches exactly.

Before searching, a separate SHA-256 fingerprint of selected paths and filesystem
metadata checks freshness without rehashing file contents. Metadata-preserving
edits can evade this fast check, so refresh explicitly when needed. Hashing does
not encrypt source text or authenticate stored indexes. See
[indexing and persistence](docs/technical/how-rag-works.md#3-create-and-store-embeddings).

See [deployment modes and GPU setup](docs/deployment.md) for repository
configuration and Compose commands.

### Search and answers

| Mode | Behavior |
|---|---|
| **Semantic** | Finds conceptually similar source text |
| **Keyword** | Matches literal terms and identifiers |
| **Hybrid** | Combines semantic and keyword rankings |
| **Iterative** | Interprets the question while assessing initial candidates, then searches gaps up to three times (the third search is unassessed) |

Choose an installed **Answer model**. The adjacent **Load model** button loads
it into memory without downloading it; this may unload another model and does
not guarantee GPU allocation. Loading can take time, and Ollama may unload the
model later. The displayed allocation is last checked, not live.
**Recheck model** refreshes status without loading or changing the selection.
The selected model and search method are shown
with each answer. Questions can contain up to 2,000 characters. Semantic,
Keyword and Hybrid request narrative answers with citations. Iterative asks the
model to answer the original question with claims and a verbatim quotation for
each citation, or report insufficient evidence. Search-planning targets do not
become final answer requirements. The application checks that every quotation
occurs in its cited excerpt and assigns citations beside each claim.
**Supporting evidence** contains the selected indexed text, and
**Search details** shows cited/not-cited selections and checked quotations. Adjacent
indexed chunks can complete cut-off lines, but wider context can still be
missing. Quotation matching does not verify relevance or factual support.
All methods return up to six chunks. When the seventh-ranked candidate adds a
missing documentation or code type, it can replace a chunk of the opposite type.
This preference does not verify relevance or guarantee a mix.
Invalid structured responses are errors. Reported
interpretation, gaps and sufficiency are model assessments, not independently
verified facts.

While answering, **Ask** changes to **Stop**. Stop requests cancellation and
discards the interrupted answer. An in-progress local operation may need to
finish before another question can start; Ollama does not confirm when its
inference has stopped. Streamlit's own Stop remains available during indexing.
The app allows up to four answer workers per process; if all are busy, retry
after an answer or cancellation finishes. An answer is also cancelled after
two minutes without a browser heartbeat; a suspended tab or sleeping device
can trigger this.

See [Iterative search](docs/technical/iterative-search.md) and the
[search modes specification](docs/plans/search-modes-spec.md).

### Read-only MCP retrieval

The optional MCP server exposes `list_repositories` and
`search_repositories` over stdio. It reads only configured, current published
indexes and returns up to six indexed excerpts with repository-relative paths
and line ranges. It does not answer questions, build indexes, sync Git, write
files or download embeddings. The `mcp` Compose profile mounts the repository,
index and embedding cache read-only and does not connect to Ollama. A Podman
managed-Git discovery smoke test and a separate VS Code search against a
synthetic repository passed. The generated source link did not resolve when
the repository was nested below the VS Code workspace root. Deployment and
client validation are complete for the tested configurations. See
[MCP deployment and limitations](docs/deployment.md#mcp-retrieval).

### Status and troubleshooting

| Situation | What to do |
|---|---|
| **Ask** is unavailable | Install or select an available answer model |
| Evidence is missing or stale | Select the repository and build or refresh its index |
| All repositories cannot answer | Build and refresh each repository before selecting All |
| Indexing or model errors appear | Inspect `docker compose ... logs app ollama` |

The UI reports repository-check, retrieval, model-response and total timing.
Answer cards include repository, path and line citations.
Citations and retrieved excerpts require human verification.

### Limits and safety

- Repository mounts are read-only and local to your machine.
- Source excerpts are untrusted and can contain prompt-injection text.
- Model links, images and raw HTML are not rendered as active content.
- Indexed data contains source text and must be treated as sensitive.
- Index metadata checks can miss changes that preserve selected file metadata;
  refresh explicitly after external changes.
- Stopping the stack preserves indexes and models. Use `down --volumes` only
  if you intentionally want to delete them.

Keep the same Compose override files for `up`, `stop`, `exec` and `down`.
For model, offline, CPU-tuning and volume details, see
[container installation](deploy/readme-docker.md) and
[deployment modes](docs/deployment.md).

## Development and validation

Use Python 3.11 in a virtual environment and Git:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m coverage run -m pytest
.\.venv\Scripts\python.exe -m coverage report
docker compose --env-file .env -f deploy\docker\compose.yaml config --quiet
```

The tests use small fixtures and fake embeddings/models; they do not prove real-model answer quality. For an opt-in end-to-end check, run the setup above against the simulator, ask the questions in the [evaluation guide](docs/evaluation.md), inspect citations, then restart the stack and verify persistence.

The coverage report combines statement and branch coverage for the `src/repo_core`
shared library and the `src/repo_rag` and `src/repo_mcp` adapters. Tests live in
matching `tests/repo_core`, `tests/repo_rag` and `tests/repo_mcp` folders;
shared fixtures remain in `tests/conftest.py`. Coverage fails below 85%,
rounded to two decimal places. CI runs the same check.

The [Validate workflow](.github/workflows/ci.yml) runs workflow lint, Python,
Compose and presentation validation in parallel. Its required **Build and test**
check succeeds only when all four jobs succeed; failed, cancelled or skipped
jobs fail the gate. It runs for pull requests, pushes to `main` and manual
dispatches. Superseded pull-request runs are cancelled; pushes and manual runs
remain independent. Job timeouts are 10 minutes for workflow lint, 30 for Python,
45 for Compose, 15 for presentation and 5 for the final gate.

The Compose job validates local, managed and MCP profile configuration, builds
the separate Streamlit and MCP images and runs a five-minute startup smoke
test. The smoke test starts only the Streamlit application,
with Hugging Face offline mode and an ephemeral loopback port, checks Streamlit's
health endpoint, prints container logs and removes its isolated containers and
volumes. It does not start Ollama, download models, exercise a browser session,
or verify indexing, answers or full-stack integration.

The Compose image bundles the pinned Mermaid renderer. For a direct Streamlit
run, install and build that asset first:

```powershell
Set-Location src\repo_rag\mermaid
npm.cmd ci
npm.cmd run build
Set-Location ..\..\..
```

## Presentation development

See the [presentation technical guide](docs/technical/presentation.md)
for build, local preview, asset, safety, and GitHub Pages publishing details.
