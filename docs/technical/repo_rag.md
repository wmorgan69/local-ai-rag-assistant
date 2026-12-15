# Shared Core and Streamlit Adapter

The `src/repo_core` package contains shared repository discovery, scanning,
indexing, freshness validation, retrieval, contracts and source-selection
services. `src/repo_rag` is the Streamlit adapter. `src/repo_mcp` is a
separate MCP adapter. Neither adapter imports the other; both use the same
core implementation. They are built as separate container images and share
pinned core requirements from `requirements-core.txt`.

## Module map

### `repo_core`

| Module | Responsibility |
|---|---|
| [repository.py](../../src/repo_core/repository.py) | Configured discovery and explicit managed-clone synchronization |
| [scanner.py](../../src/repo_core/scanner.py) | Git-aware file selection and safe text loading |
| [chunking.py](../../src/repo_core/chunking.py) | Chunks with repository-relative line provenance |
| [indexing.py](../../src/repo_core/indexing.py) | Embeddings, FAISS creation/loading/search and index metadata |
| [cpu_tuning.py](../../src/repo_core/cpu_tuning.py) | CPU tuning and embedding synchronization |
| [retrieval.py](../../src/repo_core/retrieval.py) | Ranking, grounded prompts and citation validation |
| [services.py](../../src/repo_core/services.py) | Shared repository labels, pinned snapshots, freshness and retrieval orchestration |

### `repo_rag`

| Module | Responsibility |
|---|---|
| [app.py](../../src/repo_rag/app.py) | Streamlit UI and index lifecycle |
| [answer_worker.py](../../src/repo_rag/answer_worker.py) | Session-owned answer execution, progress and cancellation |
| [mermaid.py](../../src/repo_rag/mermaid.py) | Local Mermaid preview extraction and rendering |
| [ollama_transport.py](../../src/repo_rag/ollama_transport.py) | Cancellable, bounded Ollama HTTP streaming |

See the [MCP adapter guide](repo_mcp.md) for the independent read-only MCP
boundary and deployment behavior.

## `app.py`

The Streamlit application reads configuration from environment variables:

- `REPOSITORY_ROOT`
- `REPOSITORY_LABEL`
- `INDEX_DIR`
- `EMBEDDING_MODEL`
- `EMBEDDING_CPU_TUNE`
- `EMBEDDING_REUSE`
- `OLLAMA_URL`
- `OLLAMA_MODEL`
- `OLLAMA_MODELS`
- `REPOSITORY_URL`
- `REPOSITORY_URLS`

At startup, it checks which Ollama models are installed and loads or builds an
index when an individual repository is selected. **All repositories** requires
every index to be valid and current; it does not build missing indexes. The UI
does not download Ollama models. The `deploy/docker-dev-start.sh` helper starts
Ollama, waits up to 30 seconds for its API, and ensures `OLLAMA_MODEL` plus any
comma-separated `OLLAMA_MODELS` entries are installed before its final
app-start command. The UI supports:

- Repository and model status.
- Selecting an installed Ollama answer model; iterative planning uses that
  same selected model.
- Semantic, Keyword, Hybrid and Iterative search selection.
- Initial and explicit index builds.
- Repository-change detection.
- Question submission.
- Answer cancellation, with Streamlit's Stop retained for indexing.
- Answer, search-method attribution and timing display.
- Expandable retrieved-source excerpts.
- Scan, build, model and index errors.

The embedding model is cached with Streamlit's resource cache. The index build
lock prevents concurrent builds in the process.

Answer workers are session-owned and limited to four per process. Stop requests
cancellation and closes the active Ollama request; it does not confirm that
Ollama inference has stopped. Retrieval checks cancellation cooperatively, so
an embedding operation already in progress may need to finish first. Late
answers are discarded. A two-minute browser-heartbeat lease cancels abandoned
answers; browser suspension can also expire it. The transport bounds response
bytes and characters, uses a per-operation timeout and a five-minute total
limit for ordinary model calls, and also respects the remaining iterative-search
deadline.

Each question is timed in phases:

1. Repository check.
2. Embedding and retrieval.
3. Local model response.
4. Total.

## `scanner.py`

The scanner:

- Resolves the repository root.
- Requires the root to be a Git repository.
- Uses `git ls-files` and Git ignore rules.
- Includes selected source/documentation extensions, `requirements.txt`,
  and extensionless `Dockerfile` files. Other `.txt` files are not included.
- Excludes generated directories and common credential or secret paths.
- Rejects symlinks, missing files, oversized files and binary content.
- Reads files as UTF-8.
- Skips and reports files matching limited secret-detection heuristics.
- Produces a stable fingerprint of selected file content.
- Produces a separate file-state snapshot for fast stale-index checks.

The scanner deliberately reports skipped files rather than silently indexing
them. Exclusions and heuristics can miss secrets and flag harmless examples;
they do not detect or eliminate malicious text. For `requirements.txt`, URL
user information and recognized credential-like query parameters trigger a
skip, with both URL-decoded and encoded credential components filtered from
other candidate files. Recognized sensitive query parameters (including
`key`) or short URL user-info credentials fail the scan closed because they
cannot be safely filtered across files. Ordinary parameters such as
`download=1` remain indexable. Query-parameter names and credential values are
URL-decoded before checking; aliases include `auth_token`, `secret_key` and
`session_token`.
This detection remains heuristic. Reads are unbuffered and bounded by the
per-file and aggregate scan-byte limits, with observed file growth rejected
and short reads retried until the expected size or end-of-file.
Changing the scan policy requires rebuilding existing indexes.

## `chunking.py`

The `Chunk` dataclass contains:

- `path`
- `start_line`
- `end_line`
- `text`

`split_file` creates chunks of up to 1,000 characters with 200-character
overlap. Chunk boundaries are measured in characters, not tokens or AST nodes.
Line numbers are derived from the original source text.

## `indexing.py`

`create_embeddings` creates a Hugging Face embedding implementation configured
for CPU and normalized embeddings.

`build_index`:

1. Converts every source file into chunks.
2. Reuses matching vectors from a compatible current index and embeds remaining
   chunks in batches.
3. Validates the returned vector count and dimensions.
4. Normalizes vectors.
5. Builds a FAISS `IndexFlatIP`.
6. Writes chunks and metadata as JSON.
7. Atomically publishes a generation through `current`.

`load_index` validates:

- Generation format.
- Metadata version.
- Repository identity.
- Fingerprint format.
- Embedding model.
- Chunk settings.
- FAISS/vector and chunk metadata consistency.

`search` is the existing semantic FAISS search. It embeds the question and
merges ranked candidates; technology-stack questions also receive a second
implementation-focused query for a single repository. `search_all` ranks
original-question candidates globally across the selected repositories.

`keyword_search` and `keyword_search_all` match literal, case-insensitive terms
against indexed chunk text and rank by term coverage, frequency, and stable
repository/path/line order. `hybrid_search` and `hybrid_search_all` combine
semantic and keyword rankings with reciprocal rank fusion, rather than
comparing their raw scores.

## `retrieval.py`

`answer_question` refuses empty questions and returns a clear no-source
response when retrieval finds nothing.

`iterative_search` combines a Hybrid bootstrap, original-question semantic
candidates and bounded literal search rounds. Original-question anchors can
match independently; their coverage takes priority in lexical ranking. Planning
first interprets the question while assessing initial excerpts, then retains that
objective, required evidence, distinctions and source-linked model assessments
across prompt windows. It validates references and reports gaps and stop reasons.
An initially sufficient assessment skips literal search; otherwise a first
literal search is attempted. At most two later sourced assessments follow,
so third-round results are unassessed. Those assessments are not verified claims. The
application semantically reranks the bounded final candidate union and defers
overlapping excerpts and repeated vendored-file chunks. Planning errors and resource-limit
failures are reported rather than silently switching methods. See
[Iterative search](iterative-search.md) for bounds, stop conditions and
limitations.

For a normal answer, `answer_question` creates a numbered context block
containing the selected source text and line ranges. It sends the prompt to a
caller-provided generation function. By default it requests a narrative and
checks citation numbers; uncited narratives retain the existing warning.
For Iterative, `answer_worker.answer` extends candidate edge lines from adjacent,
overlapping chunks in the same index, then calls `evaluate_evidence` with up to
six ranked excerpts and the original question. The planner's interpretation
guides searches, not answer acceptance, and is not passed to this call.
The schema-constrained response contains claims with option IDs and exact
quotations. Every quotation must occur in that specific option's text;
citations are assigned beside each claim by the application. An empty claims
array means insufficient information. Invalid IDs, absent quotations and
malformed responses are errors, not automatic fallback answers.

The UI shows the explanation as **Answer** and the source text literally in
collapsed **Supporting evidence**. It warns when adjacent indexed data cannot
complete an edge line and advises inspecting wider context. Neither the model's
explanation nor its sufficiency judgment is independently verified. Search
details show quotation matches and source selections; a matching quotation
proves presence only, not that it supports the claim.

## `repository.py`

The optional managed-clone mode:

- Accepts only public GitHub HTTPS URLs.
- Requires an existing repository volume.
- Disallows symlinks, submodules and unsupported Git configuration.
- Refuses dirty, ignored or untracked changes.
- Fetches and fast-forwards only when the update is linear.
- Never executes the repository's code or hooks.

The application mounts this clone read-only. Repository updates are explicit
synchronization operations, not background app behavior.
