# Git Repository local AI and RAG Assistant

Local RAG, read-only MCP and optional VS Code Ollama

---

## Learning RAG through a repository explorer

I built this project to understand RAG by applying it to Git repository
exploration.

I'm sharing it as a practical example for others exploring local AI and RAG.

**Example repository:** `light-controller-simulator`

---

## How RAG works

![Implemented architecture: browser to Streamlit, authenticated API to shared core and Ollama; independent MCP adapter also uses shared core](rag-flow.svg)

The browser communicates with Streamlit; the Streamlit app calls the
authenticated API. The API uses the shared core and its private backend
connection to Ollama; the independent MCP adapter also uses the shared core.

---

## Local Docker composition

![Declared Compose boundaries: Streamlit UI connects to API; API and Ollama share backend network; MCP is isolated; deployment is unverified](docker-compose.svg)

Loopback-only UI · read-only repository · private Ollama · persistent data

---

## Read-only MCP retrieval

![Read-only MCP request flow: the client sends a listed repository ID, query and method; rag_repo.core checks repository identity and index freshness; retrieval returns cited excerpts or an explicit error without partial results.](mcp-flow.svg)

Separate adapters share `rag_repo.core`; the client supplies a listed ID, query and method, and retrieval returns cited excerpts or an explicit error. The repository and index remain unchanged. A client may send excerpts to a remote model; verify its configuration for local-only use. [Read the mobile-friendly flow summary](mcp-flow.html).

---

## Optional VS Code Ollama integration

![Optional host-to-Ollama loopback mapping alongside implemented Streamlit-to-API-to-Ollama flow; host forwarding and deployment are unverified](vscode-ollama-integration.svg)

VS Code uses installed Ollama, not repository search. Host publishing is
private by default; `--host-ollama` opts in to `127.0.0.1:11434`. This optional
host mapping does not replace the app's API-mediated path; MCP remains isolated.
Verify host forwarding and provider behavior on the target setup.

---

## Configure `.env`

Example managed Git configuration:

```dotenv
APP_PORT=8501
REPOSITORY_URL=https://github.com/wmorgan69/light-controller-simulator.git
OLLAMA_MODEL=mimo-v2.6:9b
OLLAMA_MODELS=qwen2.5-coder,llama3.1:8b,qwen3.5:9b-q4_K_M,phi4,qwen3:8b,ministral-3:8b
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2
# Set to 1 after the embedding model has been cached to force offline model loading.
HF_HUB_OFFLINE=0
```

Use a local `REPOSITORY_PATH` instead of `REPOSITORY_URL` for local mode.

---

## Start the app

From the project root, use Bash, WSL or Git Bash:

```bash
bash deploy/docker-dev-start.sh --git --gpu
```
<!-- .element: class="startup-command" -->

- Sync the managed clone first; see `deploy/readme-docker.md`.
- Omit `--git` when using a local `REPOSITORY_PATH`.
- This command enables NVIDIA GPU acceleration; remove `--gpu` for CPU inference and use it only with a supported, configured NVIDIA container runtime.
- The script starts Ollama and pulls configured models only if they are missing. The first download may take a while. The app lists models configured in `.env` and shows whether they are installed; selecting one does not download it.

Open `http://localhost:8501` after the script finishes.

---

## Streamlit UI: repository readiness

![Streamlit screenshot: Sample repository is marked index ready, the model and Semantic method are selected, and the main panel contains a telemetry question.](ui-desktop.png)

_Earlier Streamlit UI screenshot from a disposable repository fixture; index and model states are illustrative. Its Iterative explanation is outdated: current app evaluates multiple sources within a bounded search. This is not an MCP client screenshot._

---

## Try it

1. Select a repository; a missing index builds with visible progress.
2. Ask: **How does Instrumentation receive telemetry?**
3. Expand the source cards and verify paths and line ranges.
4. Refresh explicitly after changing repository files.

---

## Building with coding agents

- **Guidance:** project plans, UX concepts and technical documentation
- **Implementation:** coding agents assist with scoped changes
- **Validation:** tests and human review
- Human judgment determines which changes are accepted.

---

## Limitations and safe use

- Repository text is untrusted and may contain prompt injection or sensitive content.
- Exclusions and secret heuristics reduce exposure but can miss secrets or flag examples; inspect repositories before indexing.
- Prompt instructions reduce injection risk but cannot guarantee the model will ignore malicious text.
- Answers can be wrong. A citation is not proof that its source supports the claim.
- Keep the unauthenticated UI local and do not expose it to untrusted networks.
