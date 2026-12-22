# Python and the application: getting started

This guide introduces the language and application shape used by the core
assistant. It assumes basic command-line use; it is not a full Python course.
Use Python 3.11, matching the supported application runtime.

## 1. Create a development environment

From the repository root, create and activate a virtual environment, then
install the development requirements.

PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
```

Bash:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

The virtual environment keeps this project's dependencies separate from
system Python. The development requirements include the application
dependencies and tools used by the test and lint workflows. Use the exact
requirements files and versions in this repository rather than installing
packages ad hoc.

## 2. Read the application structure

- [`packages/python/src/rag_repo/core/`](../../../../packages/python/src/rag_repo/core/) contains shared repository
  discovery, scanning, chunking, indexing and retrieval behavior.
- [`packages/python/src/rag_repo/api/`](../../../../packages/python/src/rag_repo/api/) provides the
  authenticated FastAPI service, which owns repository operations, indexing,
  retrieval and answer jobs.
- [`apps/streamlit/src/rag_ui/app.py`](../../../../apps/streamlit/src/rag_ui/app.py) builds the Streamlit
  interface; its API client sends operations to the service rather than calling
  the shared core directly.
- [`packages/python/src/rag_repo/api/answer_worker.py`](../../../../packages/python/src/rag_repo/api/answer_worker.py)
  runs answer work in the API process, away from Streamlit's UI thread.
- [`packages/python/src/rag_repo/mcp/server.py`](../../../../packages/python/src/rag_repo/mcp/server.py) exposes the
  separate read-only MCP adapter over the shared core.
- [`tests/`](../../../../tests/) contains deterministic tests using fixtures and
  substitute model/embedding implementations; regular tests do not require a
  live language model.

```mermaid
flowchart TD
accTitle: Application boundaries
accDescr: Streamlit sends authenticated HTTP requests to the API. The API and independent MCP adapter use the shared core. Tests exercise components with controlled dependencies.
    UI[Streamlit UI] -->|Authenticated HTTP| API[FastAPI service]
    API --> Core[Shared rag_repo.core]
    MCP[MCP adapter] --> Core
    Tests[Tests and fakes] -. exercise .-> Core
    Tests -. exercise .-> API
    Tests -. exercise .-> UI
    Tests -. exercise .-> MCP
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

The diagram shows the implemented boundaries, not a promise that every test
covers every component.

Python modules group related code. Functions transform inputs and return
results; dataclasses such as `Chunk` in
[`chunking.py`](../../../../packages/python/src/rag_repo/core/chunking.py) give related values named
fields. Type annotations document expected interfaces and help tools catch
inconsistencies. Exceptions report failures to callers; they should not be
silently turned into apparently successful results.

## 3. Run focused checks

From the repository root, the following commands check style and run tests:

```powershell
python -m ruff check .
python -m ruff format --check .
python -m pytest
```

Tests use small temporary repositories and fake embeddings/models to exercise
behavior deterministically. Passing tests does not establish local model answer
quality. For container-backed operation, follow the
[quick start](../../../../README.md#quick-start) and
[deployment guide](../../../deployment.md); do not run the Streamlit app against
an arbitrary repository without reviewing its contents first.

## 4. A useful first code-reading exercise

Trace how a source file becomes an indexed chunk:

1. Find candidate files and safety checks in
   [`scanner.py`](../../../../packages/python/src/rag_repo/core/scanner.py).
2. Follow text splitting and line-range tracking in
   [`chunking.py`](../../../../packages/python/src/rag_repo/core/chunking.py).
3. Find how chunks are embedded and published in
   [`indexing.py`](../../../../packages/python/src/rag_repo/core/indexing.py).

For the full flow, continue to the
[RAG and search guide](../../rag-and-search/rag-pipeline.md).

## Review questions

<details><summary>What does a virtual environment isolate?</summary>

> Its installed Python packages are isolated from the system environment and
> other projects. This lets the project use its declared dependencies without
> replacing packages in a different environment.

</details>

<details><summary>Where are the project&#x27;s dependency versions recorded?</summary>

> In the repository's requirements files; use those files rather than guessing
> versions. For example, the development requirements include the application
> dependencies and tools used by the local checks.

</details>

<details><summary>Where would you inspect shared scanning and indexing behavior?</summary>

> In `packages/python/src/rag_repo/core/`, including `scanner.py`, `chunking.py`
> and `indexing.py`. Together they show how candidate files become source-linked
> chunks and how those chunks are indexed.

</details>

<details><summary>What is the difference between the Streamlit and MCP adapters?</summary>

> Streamlit provides the browser UI; MCP exposes retrieval tools to clients.
> Streamlit sends requests to the authenticated API, which uses the shared core.
> MCP is an independent read-only adapter that uses the shared core directly.
> The UI does not call the core directly.

</details>

<details><summary>Why use a dataclass such as <code>Chunk</code>?</summary>

> It groups related source text and metadata into named fields. For example, the
> path and line range stay associated with the excerpt they identify.

</details>

<details><summary>Do type annotations automatically reject invalid runtime input?</summary>

> No. They describe intended interfaces and help analysis; explicit runtime
> validation remains necessary.
> For example, the chunker must still reject an invalid overlap even when its
> parameters have integer annotations.

</details>

<details><summary>What do the local Ruff and pytest commands check?</summary>

> Ruff checks lint and formatting rules; pytest runs the automated test suite.
> These checks cover different concerns: a correctly formatted program can still
> produce an incorrect result.

</details>

<details><summary>Why don&#x27;t fake-model tests establish answer quality?</summary>

> Fakes control dependencies for deterministic behavior; they do not measure a
> real model's responses or performance. Evaluate a real model separately and
> check its answers against their cited sources.

</details>

<br>

## Further reading

- [Python: virtual environments](https://docs.python.org/3/library/venv.html)
  explains creation and isolation; use the repository's Python version and
  requirements when following this project.
