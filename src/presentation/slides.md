# Git Repository local AI and RAG Assistant

Local RAG, read-only MCP and optional VS Code Ollama

---

## 1. Purpose

- Three related but distinct workflows share infrastructure:
  - **RAG (Streamlit):** search indexed repositories and generate answers with
    source citations.
  - **MCP:** return read-only repository excerpts to a client; MCP does not
    generate answers.
  - **VS Code Ollama:** use an installed local model for inference; it does not
    search the repository index.
- Repositories are read-only; the assistant never executes repository code.
- Ollama host access for VS Code stays private by default and requires opt-in.
- The simulator is an example repository, not part of this application.
- [Watch the search-modes demo](videos/demo.html); it is Streamlit footage, not an MCP client recording.

---

## 2. How RAG works

![RAG indexing and question-answer flow](rag-flow.svg)

---

## 3. Local Docker composition

![Local Docker Compose architecture](docker-compose.svg)

Loopback-only UI · read-only repository · private Ollama · persistent data

---

## 4. Read-only MCP retrieval

![Read-only MCP request flow: the client sends a listed repository ID, query and method; repo_core checks repository identity and index freshness; retrieval returns cited excerpts or an explicit error without partial results.](mcp-flow.svg)

Separate adapters share `repo_core`; the client supplies a listed ID, query and method, and retrieval returns cited excerpts or an explicit error. The repository and index remain unchanged. [Read the mobile-friendly flow summary](mcp-flow.html).

---

## 5. Optional VS Code Ollama integration

![Local VS Code access to the project Ollama service](vscode-ollama-integration.svg)

VS Code uses installed Ollama, not repository search. Host publishing is
private by default; `--host-ollama` opts in to `127.0.0.1:11434`. Streamlit
keeps its private Compose connection and MCP remains isolated. Verify host
forwarding and provider behavior on the target setup.

---

## 6. Configure `.env`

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

## 7. Start the app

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

## 8. Streamlit UI: repository readiness

![Streamlit screenshot: Sample repository is marked index ready, the model and Semantic method are selected, and the main panel contains a telemetry question.](ui-desktop.png)

_Streamlit application screenshot from a disposable repository fixture and mock Ollama status; index and model state are illustrative. The Iterative note reflects the UI at capture time; current app code evaluates multiple sources. This is not an MCP client screenshot._

---

## 9. Try it

1. Select a repository; a missing index builds with visible progress.
2. Ask: **How does Instrumentation receive telemetry?**
3. Expand the source cards and verify paths and line ranges.
4. Refresh explicitly after changing repository files.

---

## 10. Limitations and safe use

- Repository text is untrusted and may contain prompt injection or sensitive content.
- Exclusions and secret heuristics reduce exposure but can miss secrets or flag examples; inspect repositories before indexing.
- Prompt instructions reduce injection risk but cannot guarantee the model will ignore malicious text.
- Answers can be wrong. A citation is not proof that its source supports the claim.
- Keep the unauthenticated UI local and do not expose it to untrusted networks.
