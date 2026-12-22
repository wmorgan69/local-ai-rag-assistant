# Git Repository local AI and RAG Assistant with MCP

> Local development showcase, not a production or public service. The browser UI must remain loopback-only and is not public authentication. The private RAG API uses separate bearer and session credentials. Answers and citations require human verification.

## Purpose

I built this project to explore local AI and understand how retrieval-augmented
generation (RAG) works, using a Git repository explorer as a practical example.
It follows the RAG pipeline from scanning and chunking files through embeddings,
vector search and answer generation.

It also explores optional read-only Model Context Protocol (MCP) retrieval and
local Ollama integration with VS Code. These are distinct workflows: MCP
clients control answer generation and may send excerpts to cloud models, while
VS Code inference is separate from repository retrieval and is not exposed by
default. The first RAG example repository is
[light-controller-simulator](https://github.com/wmorgan69/light-controller-simulator).

I'm sharing it in the hope that others exploring local AI and RAG find it useful.

## Quick start

From the repository root, copy `.env.example` to `.env` and configure
`REPOSITORY_PATH` for a local Git repository root or a parent of immediate Git
repository children. Then run the startup helper with Git Bash:

```bash
bash deploy/docker-dev-start.sh
```

Open the frontend chooser at `http://localhost:8501/`, or use the configured
`APP_PORT`. Streamlit is at `http://localhost:8501/streamlit/`; the
Avalonia desktop is at `/avalonia/`. Both start by default; use
`--streamlit-only` for a lighter installation. Replace `8501` in direct URLs when
`APP_PORT` is configured. Use `--podman` for Podman and `--host-ollama` to
opt into loopback-only host Ollama access. See
[container installation](deploy/readme-docker.md) for engine setup and
[deployment modes](docs/deployment.md) for direct Compose commands and managed
Git configuration.

Compose initializes persistent API verifier and Streamlit token volumes inside
the Linux container; direct/local use provisions host credentials separately.
Streamlit calls the private `api` service server-to-server; the browser does
not call the API directly. Restarting the API invalidates in-memory sessions
and jobs; MCP remains a separate read-only stdio adapter.

A local Podman deployment passed gateway, frontend and authenticated Mermaid
rendering smoke checks. The user also reports testing real-model queries in
both frontends; comprehensive end-to-end acceptance remains unverified. Older
deployments need rebuilding and recreation to use the shared gateway; see the
[evidence and overlay caveats](docs/deployment.md#optional-avalonia-desktop).
See [API credential provisioning](docs/deployment.md#api-credential-provisioning)
for the current requirements and limitations.

## Frontends

- **Streamlit:** the implemented and current browser frontend. It uses the
  authenticated private API and the [Streamlit behavior baseline](docs/plans/frontends/streamlit-behavior-baseline.md).
- **Avalonia desktop:** implemented under
  [`apps/dotnet-avalonia/`](apps/dotnet-avalonia/) and deployed locally with
  Podman and noVNC. Visual review is complete for the user-reviewed scope, and
  automated tests cover the API client and UI behavior. Screen-reader access
  and narrow-window usability are deferred for the current noVNC deployment.
  See the [Avalonia desktop specification](docs/plans/frontends/dotnet-avalonia-desktop-spec.md)
  and [Avalonia UX specification](docs/ux/frontends/dotnet-avalonia/README.md)
  for remaining validation and limitations.

Both routes share one browser origin, not a security boundary. The
desktop is one unauthenticated shared session: local browser connections can
see and control it. Loopback is not user authentication. Without the desktop
overlay, the Avalonia route is expected to redirect to a noVNC page request
that returns HTTP 503. Future
frontend routes are not implemented.

## Educational content

Explore [learning paths](docs/educational/README.md) covering Python and
Streamlit, C# and the Avalonia frontend, RAG and search, MCP, and local
AI deployment. The guides include examples, diagrams and review questions
using this project.

## Repository RAG

### Why

Code and documentation are spread across files, making unfamiliar repositories
hard to explore. Retrieving relevant excerpts gives a model repository-specific
context instead of relying on its training alone, while source citations let
you inspect the evidence. The default Streamlit/Ollama workflow keeps search
and answer generation local.

### How it works

1. **Scan and hash:** Read supported repository files without executing code,
   apply safety exclusions, and calculate content hashes for incremental indexing.
2. **Chunk and index:** Split text into source-linked chunks, create local
   embeddings, and persist a FAISS index, reusing compatible unchanged vectors.
3. **Retrieve evidence:** Search the current index for excerpts relevant to a
   question, retaining repository paths and source line ranges.
4. **Answer or hand off:** The private API generates a cited answer through
   local Ollama and returns it to Streamlit, or the independent read-only MCP
   adapter returns excerpts for a client to use. MCP clients control answer
   generation and may send excerpts to cloud models.

See [How RAG works](docs/technical/how-rag-works.md) for the detailed flow and
limitations.

![How repository RAG works](docs/diagrams/rag-flow.svg)

## MCP Integration

The optional MCP server exposes read-only `list_repositories` and
`search_repositories` tools over stdio. It reads configured repositories and
current published indexes, returning indexed excerpts with repository-relative
paths and line ranges. The server does not build indexes, sync Git, edit files
or generate answers; the MCP client decides how to use the excerpts. It shares
the repository and index with the RAG application and does not connect to
Ollama.

![Read-only MCP repository search flow](docs/diagrams/mcp-flow.svg)

See the [MCP adapter guide](docs/technical/repo_mcp.md) for tool behavior,
limits and trust boundaries, and [MCP deployment](docs/deployment.md#mcp-retrieval)
for setup.

## Local AI VS Code Integration

### Why

The optional integration lets local VS Code chat use a model already installed
in the project's Ollama service, rather than requiring a separate model runtime.
Host access stays disabled by default. For local Windows, macOS and Linux VS
Code sessions, the opt-in publishes Ollama on IPv4 loopback; Docker Engine
28.0.0 or newer is required for Docker's loopback-only guarantee. Verify
Podman or VM-backed engine forwarding on the target host. WSL, Dev Containers
and remote VS Code sessions use a different network context. This provider
does not perform RAG retrieval, and local model inference does not make every
VS Code feature offline or local-only.

### How it works

For the standard project, run `bash deploy/docker-dev-start.sh --host-ollama`
from Bash (Git Bash on Windows); use the guide's advanced Compose path for
custom projects or host ports. The opt-in adds only
`127.0.0.1:11434:11434` to the existing Ollama service and
preserves the app's private `http://ollama:11434` connection, model volumes,
repository mounts and MCP network isolation. In VS Code, install and select
the official Ollama extension only after review, then explicitly choose an
installed compatible model. Copilot BYOK availability and settings depend on
the installed VS Code version; verify the active provider and do not silently
fall back to a cloud model.

See the [VS Code Ollama integration guide](docs/how-to-guide/vscode-ollama.md)
for opt-in setup, verification, limitations and volume-preserving rollback.
The helper validates the merged Compose configuration before startup and,
when using Docker, requires Docker Engine 28.0.0 or newer. Windows/Podman
loopback networking and a local VS Code Ollama chat have been validated;
verify listener forwarding and model behavior on your own setup.

![Local VS Code access to the project Ollama service](docs/diagrams/vscode-ollama-integration.svg)

## Explore the project

**[View presentation](https://wmorgan69.github.io/local-ai-rag-assistant/)** |
**[Open demo page](https://wmorgan69.github.io/local-ai-rag-assistant/videos/demo.html)**

The presentation and search modes demo contain no index or model data.

## Documentation

- [Documentation index](docs/README.md)
- [Educational guides](docs/educational/README.md)
- [Local HTTP API](docs/technical/api.md)
- [Original project plan](docs/plans/plan.md) (historical)
- [VS Code Ollama integration guide](docs/how-to-guide/vscode-ollama.md)
- Specifications:
  - [Incremental index refresh](docs/plans/incremental-indexing-spec.md) (implemented; benchmark pending)
  - [MCP integration](docs/plans/mcp-integration-spec.md) (implemented; validation complete for tested configurations)
  - [MCP HTTP transport](docs/plans/mcp-http-transport-spec.md) (proposed)
  - [UI and RAG API separation](docs/plans/ui-api-separation-spec.md) (core
    implemented; deployment and browser end-to-end validation incomplete)
  - [VS Code Ollama integration](docs/plans/vscode-ollama-integration-spec.md) (validated on Windows/Podman and with local VS Code chat)
  - [Recorded demo page](docs/videos/demo.html)
  - [MCP showcase notes](docs/videos/mcp-showcase.md)
  - [Answer-model selection specification](docs/plans/model-selection-spec.md)
  - [Search modes specification](docs/plans/search-modes-spec.md)
- [UX concept](docs/ux/README.md)

## Technology highlights

| Technology | How it is used |
|---|---|
| **Python 3.11** | Shared API and core package for repository scanning, indexing and retrieval |
| **FastAPI** | Provides the private authenticated RAG API used by frontend clients |
| **Streamlit** | Local browser UI and server-to-server API client |
| **LangChain integrations** | Connects Hugging Face embeddings and Ollama models to the RAG pipeline |
| **Sentence Transformers** | Generates local text embeddings with `all-MiniLM-L6-v2` |
| **FAISS** | Stores and searches the persistent vector index |
| **Ollama** | Runs local answer models; `mimo-v2.6:9b` is the default answer model |
| **Docker Compose** | Runs the application and Ollama privately on the local machine |
| **Mermaid** | Shared API preview; source remains visible when rendering is unavailable |
| **Reveal.js** | Builds the slide presentation published through GitHub Pages |
| **Git and GitHub Actions** | Enables repository inputs and automated workflow validation |
| **pytest, coverage and Ruff** | Provide tests, coverage checks and Python linting and formatting |

## Repository structure

```text
apps/
  streamlit/                 # Browser UI and API client
  presentation/              # Reveal.js presentation and site
packages/python/src/rag_repo/
  api/                       # HTTP API and application services
  core/                      # Shared repository, indexing and retrieval logic
  mcp/                       # Independent read-only stdio adapter
deploy/docker/               # Compose files and service-specific container assets
  api/                       # API image and credential provisioner
  avalonia/                  # Avalonia and remote-desktop images/scripts
  mcp/                       # MCP image
  repository-sync/           # Managed Git sync image
  streamlit/                 # Streamlit and browser gateway images/scripts
tests/
  apps/streamlit/            # UI and API-client tests
  apps/dotnet-avalonia/      # Avalonia UI/API-client tests
  python/api/                # API tests
  python/core/               # Shared-core tests
  python/mcp/                # MCP tests
  deployment/                # Container and deployment tests
```

## Development and runtime tools

### Running the application

- **Container engine and Compose:** Choose [Docker](https://www.docker.com/)
  with Compose or [Podman](https://podman.io/) with a Compose provider. Desktop
  applications are optional; see [container installation](deploy/readme-docker.md)
  for supported setup and platform limitations.
- **Bash:** Runs the startup helper; use Git Bash on Windows.
- **Git:** Clone this project and work with the repositories being indexed.
- **Web browser:** Opens the local Streamlit interface.
- **Ollama:** The Compose stack runs the model service; a separate host
  installation is not required for the container workflow.

### Development and optional tools

- **Python 3.11:** Runs the application directly and supports local development
  and tests. The container workflow supplies its own Python runtime.
- **Node.js and npm:** Node.js 22 is used in CI for the presentation build
  and tests.
- **pytest, coverage and Ruff:** Run Python tests, coverage, lint and format
  checks; install them from `requirements-dev.txt`.
- **Playwright and Chromium:** Support browser-backed presentation tests; see
  the [presentation guide](docs/technical/presentation.md) for setup.
- **Visual Studio Code:** Optional editor and MCP client. The
  [Ollama integration](docs/how-to-guide/vscode-ollama.md) is a separate opt-in.
- **GitHub Actions:** Runs validation and security workflows on GitHub; see
  [Git workflows](docs/technical/git-workflows.md) for checks and limitations.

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

Open `http://localhost:8501/` after starting the stack and choose Streamlit,
or go directly to `http://localhost:8501/streamlit/`. Replace `8501` with
`APP_PORT` when configured.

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
| **Ask** is unavailable | Check that the selected repository indexes are current and an answer model is available |
| Evidence is missing or stale | Select the repository and build or refresh its index |
| All repositories cannot answer | Build and refresh each repository before selecting All |
| Indexing or model errors appear | Inspect `docker compose ... logs streamlit api ollama` |

The UI reports repository-check, retrieval, model-response and total timing.
Answer cards include repository, path and line citations.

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

### AI-assisted development

This project also explores AI-assisted software development. The [plans](docs/plans/),
[UX concepts](docs/ux/) and [technical documentation](docs/technical/) give
coding agents project context. Agents assist with implementation; the developer
directs the work, reviews proposed changes and uses tests to validate them.
Human judgment remains responsible for decisions and acceptance.
See [how repository agents work](docs/technical/how-agents-work.md) for the
agent workflow, reviews and test-first development.

### Development setup

Use Python 3.11 in a virtual environment and Git. On Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

Mermaid previews use an isolated renderer behind the API. Default
Compose includes it; retrieved source remains available if a preview fails.
See the [deployment guide](docs/deployment.md#mermaid-renderer) for isolation
requirements and validation limits.

### Validation

Run the automated checks on Windows:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m coverage run -m pytest
.\.venv\Scripts\python.exe -m coverage report
docker compose --env-file .env -f deploy\docker\compose.yaml config --quiet
```

The tests use small fixtures and fake embeddings/models; they do not prove real-model answer quality. For an opt-in end-to-end check, run the setup above against the simulator, ask the questions in the [evaluation guide](docs/evaluation.md), inspect citations, then restart the stack and verify persistence.

The coverage report includes shared core, MCP and Streamlit modules plus the
API answer-worker and Ollama-transport modules. API authentication, lifecycle,
server, service and volume-initializer modules have dedicated tests but remain
outside the coverage threshold, matching the prior coverage scope. Tests live in
`tests/python/api`, `tests/python/core`, `tests/python/mcp` and
`tests/apps/streamlit` folders;
shared fixtures remain in `tests/conftest.py`. Coverage fails below 85%,
rounded to two decimal places. CI runs the same check.

The [Validate workflow](.github/workflows/ci.yml) runs workflow lint, Python,
Avalonia, Compose and presentation validation in parallel. Its aggregate
**Build and test** check succeeds only when all five jobs succeed; failed,
cancelled or skipped jobs fail the gate. Whether it is required to merge depends
on the repository's GitHub rules. It runs for pull requests, pushes to `main` and
manual dispatches. Superseded pull-request runs are cancelled; pushes and manual
runs remain independent. Job timeouts are 10 minutes for workflow lint, 30 for
Python, 15 for Avalonia, 45 for Compose, 15 for presentation and 5 for the final
gate.

The Compose job validates local, managed and MCP profile configuration, builds
the API, Streamlit and gateway images plus separate MCP and managed-sync images,
and runs a five-minute startup smoke test. The smoke test starts Ollama, the API
and Streamlit with Hugging Face offline mode and an ephemeral loopback port,
checks the API and Streamlit health endpoints, prints container logs and removes
its isolated containers and volumes. It does not download models, exercise a
browser session, or verify indexing, answers or full-stack integration.

## Presentation development

See the [presentation technical guide](docs/technical/presentation.md)
for build, local preview, asset, safety, and GitHub Pages publishing details.
Run `bash apps/presentation/preview.sh` for a one-command build and local
preview; open the printed loopback URL to review the slides.
