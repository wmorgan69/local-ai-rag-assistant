# Python and Streamlit: getting started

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

- [`src/repo_core/`](../../../src/repo_core/) contains shared repository
  discovery, scanning, chunking, indexing and retrieval behavior.
- [`src/repo_rag/app.py`](../../../src/repo_rag/app.py) builds the Streamlit
  interface and wires user actions to application services.
- [`src/repo_rag/answer_worker.py`](../../../src/repo_rag/answer_worker.py)
  runs answer work away from Streamlit's UI thread.
- [`src/repo_mcp/server.py`](../../../src/repo_mcp/server.py) exposes the
  separate MCP adapter.
- [`tests/`](../../../tests/) contains deterministic tests using fixtures and
  substitute model/embedding implementations; regular tests do not require a
  live language model.

```mermaid
flowchart TD
accTitle: Application boundaries
accDescr: Streamlit and MCP are separate adapters over shared core behavior. Tests exercise the components with controlled dependencies.
    UI[Streamlit adapter] --> Core[Shared repo_core]
    MCP[MCP adapter] --> Core
    Tests[Tests and fakes] -. exercise .-> Core
    Tests -. exercise .-> UI
    Tests -. exercise .-> MCP
```

The diagram shows dependency direction, not a network request or a promise
that every test covers every component.

Python modules group related code. Functions transform inputs and return
results; dataclasses such as `Chunk` in
[`chunking.py`](../../../src/repo_core/chunking.py) give related values named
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
[quick start](../../../README.md#quick-start) and
[deployment guide](../../deployment.md); do not run the Streamlit app against
an arbitrary repository without reviewing its contents first.

## 4. A useful first code-reading exercise

Trace how a source file becomes an indexed chunk:

1. Find candidate files and safety checks in
   [`scanner.py`](../../../src/repo_core/scanner.py).
2. Follow text splitting and line-range tracking in
   [`chunking.py`](../../../src/repo_core/chunking.py).
3. Find how chunks are embedded and published in
   [`indexing.py`](../../../src/repo_core/indexing.py).

For the full flow, continue to the
[RAG and search guide](../rag-and-search/rag-pipeline.md).

## Review questions

Select a chevron to reveal the answer.

<div>
<strong>1. What does a virtual environment isolate?</strong>
<details><summary aria-label="Show answer to question 1: What does a virtual environment isolate?" title="Show answer to question 1: What does a virtual environment isolate?">&#8203;</summary>

Its Python packages are isolated from the system environment and other projects.

</details>
</div>

<div>
<strong>2. Where are the project&#x27;s dependency versions recorded?</strong>
<details><summary aria-label="Show answer to question 2: Where are the project&#x27;s dependency versions recorded?" title="Show answer to question 2: Where are the project&#x27;s dependency versions recorded?">&#8203;</summary>

In the repository's requirements files; use those files rather than guessing
versions.

</details>
</div>

<div>
<strong>3. Where would you inspect shared scanning and indexing behavior?</strong>
<details><summary aria-label="Show answer to question 3: Where would you inspect shared scanning and indexing behavior?" title="Show answer to question 3: Where would you inspect shared scanning and indexing behavior?">&#8203;</summary>

In `src/repo_core/`, including `scanner.py`, `chunking.py` and `indexing.py`.

</details>
</div>

<div>
<strong>4. What is the difference between the Streamlit and MCP adapters?</strong>
<details><summary aria-label="Show answer to question 4: What is the difference between the Streamlit and MCP adapters?" title="Show answer to question 4: What is the difference between the Streamlit and MCP adapters?">&#8203;</summary>

Streamlit provides the browser UI; MCP exposes retrieval tools to clients.
They are separate interfaces over shared core behavior.

</details>
</div>

<div>
<strong>5. Why use a dataclass such as <code>Chunk</code>?</strong>
<details><summary aria-label="Show answer to question 5: Why use a dataclass such as Chunk?" title="Show answer to question 5: Why use a dataclass such as Chunk?">&#8203;</summary>

It groups related source text and metadata into named fields.

</details>
</div>

<div>
<strong>6. Do type annotations automatically reject invalid runtime input?</strong>
<details><summary aria-label="Show answer to question 6: Do type annotations automatically reject invalid runtime input?" title="Show answer to question 6: Do type annotations automatically reject invalid runtime input?">&#8203;</summary>

No. They describe intended interfaces and help analysis; explicit runtime
validation remains necessary.

</details>
</div>

<div>
<strong>7. What do the local Ruff and pytest commands check?</strong>
<details><summary aria-label="Show answer to question 7: What do the local Ruff and pytest commands check?" title="Show answer to question 7: What do the local Ruff and pytest commands check?">&#8203;</summary>

Ruff checks lint and formatting rules; pytest runs the automated test suite.

</details>
</div>

<div>
<strong>8. Why don&#x27;t fake-model tests establish answer quality?</strong>
<details><summary aria-label="Show answer to question 8: Why don&#x27;t fake-model tests establish answer quality?" title="Show answer to question 8: Why don&#x27;t fake-model tests establish answer quality?">&#8203;</summary>

Fakes control dependencies for deterministic behavior; they do not measure a
real model's responses or performance.

</details>
</div>

<br>

## Further reading

- [Python: virtual environments](https://docs.python.org/3/library/venv.html)
  explains creation and isolation; use the repository's Python version and
  requirements when following this project.
