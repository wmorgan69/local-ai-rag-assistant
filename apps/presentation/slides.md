# Git Repository local AI and RAG Assistant with MCP and Agent Harness

Local RAG, read-only MCP, experimental agent harness and optional VS Code Ollama

---

<!-- .slide: class="learning-introduction" -->
## Learning RAG through a repository explorer

I built this project to understand RAG by applying it to Git repository
exploration.

I'm sharing it as a practical example for others exploring local AI and RAG.

**Example repository:** `light-controller-simulator`

### Context-driven Agent

One bounded harness adapts to the selected context: without a repository it
offers display-only code and Mermaid tools; with one or All repositories it
adds read-only search and inspection over current indexes.

### Multiple UI examples

The project demonstrates multiple UIs: Python with Streamlit and C# with Avalonia.

---

## How RAG works

![Implemented architecture: browser to Streamlit, authenticated API to shared core and Ollama; independent MCP adapter also uses shared core](rag-flow.svg)

The browser communicates with Streamlit; the Streamlit app calls the
authenticated API. The API uses the shared core and its private backend
connection to Ollama; the independent MCP adapter also uses the shared core.

---

## Repository-scoped Agent

![Agent model harness flow: the server validates each structured model action, limits read-only search and inspect tools, and returns an answer or explicit terminal outcome with ordered activity.](agent-model-harness-flow.svg)

The model proposes bounded Hybrid search, inspection, evidence-associated
display and finish actions. The server validates them against the captured
repository scope and index snapshot. Four tool steps, five decisions and a
300-second deadline bound each run. Verify answers and citations against the
supplied excerpts.

---

## Repository-free Agent

![Repository-free Agent harness flow: the server validates display-only code and Mermaid actions, publishes partial output and returns an unverified answer or explicit failure.](agent-harness-repository-free-answer-flow.svg)

The same Agent harness needs no repository or index in this context. It offers
validated code and Mermaid display actions without executing or saving code;
isolated previews are optional. Output is model-generated, unverified and not
repository-grounded; it remains partial on failure or cancellation.

---

## Docker composition: frontend and ingress

![Declared frontend and ingress topology: a loopback gateway routes to Streamlit or the optional Avalonia desktop; both use the authenticated API.](compose-frontend-ingress.svg)

Loopback-only gateway · optional desktop · authenticated API · [Frontend text description](compose-flow.html#frontend)

---

## Docker composition: backend and infrastructure

![Declared backend topology: frontends call the API, which accesses Ollama, persistent data and an isolated Mermaid renderer; optional MCP is network-isolated and read-only.](compose-backend-infrastructure.svg)

Read-only repository · private Ollama · persistent data

Full Compose runtime validation remains incomplete. [Backend text description](compose-flow.html#backend)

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
OLLAMA_MODEL=mimo-v2.6:9b-q4_K_M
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

## Choose a frontend

![Landing page offering Streamlit and the Avalonia desktop, with a warning that the desktop is a shared session.](landing-page.png)

Choose Streamlit or Avalonia. Local users can see and control the shared desktop; loopback is not authentication.

---

## Streamlit UI

![Streamlit Chat screenshot showing a locally saved synthetic conversation, illustrative answer and source excerpt, and the pinned question composer. The displayed answer and source are not live-model evidence.](ui-desktop.png)

Synthetic fixture: the repository, answer and source excerpt are illustrative,
not live-model output or verified repository evidence.

Web application deployed with Docker and accessed in your browser.

---

## Avalonia desktop

![Avalonia desktop showing a ready repository, a question and an installed but not loaded model, with a shared-session warning.](avalonia-ui-desktop.png)

Desktop application deployed with Docker and displayed in your browser via noVNC.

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
