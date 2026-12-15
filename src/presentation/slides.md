# Git Repository local AI and RAG Assistant

Local repository search, grounded answers and citations

---

## 1. Purpose

- Learn how RAG connects search with a local language model.
- Ask questions across Git repositories and inspect the cited source.
- Repositories are read-only; the assistant never executes repository code.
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

## 5. MCP limits and privacy

- Search is limited to 2,000 query characters, six excerpts, 64 KB per response, one concurrent operation and a 120-second cooperative deadline.
- Synchronous filesystem, FAISS and embedding calls cannot be interrupted mid-call; no partial result is returned after a failure.
- Repository excerpts are untrusted data; citations do not establish relevance or correctness.
- A client may forward excerpts to a cloud model or retain them in chat history.
- No MCP client screenshot is included: the current implementation is stdio-only and a real VS Code client was not verified. The UI screenshots on the following slides show Streamlit, not MCP.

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

--

### 6.1 Start the app

From the project root, use Bash, WSL or Git Bash:

```bash
bash deploy/docker-dev-start.sh --git
```
<!-- .element: class="startup-command" -->

- Sync the managed clone first (see 6.2 and `deploy/readme-docker.md`).
- Omit `--git` when using a local `REPOSITORY_PATH`.
- Add `--gpu` only for supported NVIDIA container setups.
- The script starts Ollama and pulls configured models only if they are missing. The first download may take a while. The app lists models configured in `.env` and shows whether they are installed; selecting one does not download it.

Open `http://localhost:8501` after the script finishes.

--

### 6.2 Sync the example repository

From the project root, use Bash, WSL or Git Bash:

```bash
compose=(--env-file .env -f deploy/docker/compose.yaml
         -f deploy/docker/compose.git.yaml)
docker compose "${compose[@]}" build repository-sync
docker compose "${compose[@]}" run --rm --no-deps repository-sync
```

For updates, first run `docker compose "${compose[@]}" stop app`, then sync again and restart the app.

---

## 7. Streamlit UI: repository readiness

![Streamlit screenshot: Sample repository is marked index ready, the model and Semantic method are selected, and the main panel contains a telemetry question.](ui-desktop.png)

_Streamlit application screenshot from a disposable repository fixture and mock Ollama status; index and model state are illustrative. The Iterative note reflects the UI at capture time; current app code evaluates multiple sources. This is not an MCP client screenshot._

---

## 8. Streamlit UI: asking a question

![Streamlit question form with a telemetry question and Ask button; the note says Iterative returns quoted evidence, not a verified answer.](ui-question-panel.png)

---

## 9. Try it

1. Select a repository; a missing index builds with visible progress.
2. Ask: **How does Instrumentation receive telemetry?**
3. Expand the source cards and verify paths and line ranges.
4. Refresh explicitly after changing repository files.

---

## 10. Search and repository scope

- **Semantic** finds conceptually similar passages.
- **Keyword** finds literal, case-insensitive matches.
- **Hybrid** combines both rankings.
- **Iterative** uses bounded local-model planning to search matching excerpts.

---

## 11. Querying multiple repositories

- Select one repository or **All repositories**.
- All requires every repository to be available with a valid, current index; it does not build indexes.
- Results merge by normalized similarity; citations include repository, path and lines.

---

## 12. Status and timing

- See repository and model availability, indexing progress and operational errors.
- Follow live time for repository checks, retrieval and model response.
- The completed phase breakdown includes first-use model loading.

---

## 13. Limitations and safe use

- Repository text is untrusted and may contain prompt injection or sensitive content.
- Exclusions and secret heuristics reduce exposure but can miss secrets or flag examples; inspect repositories before indexing.
- Prompt instructions reduce injection risk but cannot guarantee the model will ignore malicious text.
- Answers can be wrong. A citation is not proof that its source supports the claim.
- Keep the unauthenticated UI local and do not expose it to untrusted networks.
