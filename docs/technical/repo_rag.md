# Shared Core and Overall Architecture

The shared Python package is `packages/python/src/rag_repo/`. Its
`rag_repo.core` library implements repository discovery, scanning, indexing,
freshness checks and retrieval. The authenticated HTTP API and the read-only
MCP server are separate adapters over that core. The Streamlit UI is a third,
presentation-only adapter: it calls the API and does not import the core for
RAG operations.

![Current implementation architecture: Streamlit calls the authenticated API; the API uses shared core and Ollama; independent MCP uses shared core.](../diagrams/architecture/rag-flow.svg)

This diagram describes implemented code boundaries. It is not the proposed
future desktop architecture in
[the UI/API separation plan](../plans/ui-api-separation-spec.md), and it does
not claim Docker Desktop/Docker Engine deployment, Windows credential provisioning or real-model
answer quality has been verified.

## Package map

| Package | Responsibility |
|---|---|
| [`rag_repo.core`](../../packages/python/src/rag_repo/core/) | Shared repository discovery, scanning, chunking, indexing, freshness, retrieval, citations and the unified Agent harness |
| [`rag_repo.api`](../../packages/python/src/rag_repo/api/) | FastAPI routes, authentication, process-local sessions/jobs, UI-independent services, answer workers and Ollama transport |
| [`rag_repo.mcp`](../../packages/python/src/rag_repo/mcp/) | Independent, read-only stdio retrieval adapter |
| [`rag_ui`](../../apps/streamlit/src/rag_ui/) | Streamlit UI, API client and local Mermaid source preview |

The API and MCP are separate processes/adapters, not calls into one shared
live service. They install shared core dependencies but use distinct
entrypoints and permission boundaries. The API publishes index generations;
MCP reads the configured repository/index/cache and does not build or write
indexes. See [API contract](api.md),
[Streamlit adapter](frontends/streamlit.md),
[MCP adapter](repo_mcp.md) and
[Docker topology](docker-infrastructure.md).

## Shared core

### Repository discovery and scanning

[`core/repository.py`](../../packages/python/src/rag_repo/core/repository.py)
resolves configured local repositories and provides an explicit managed-clone
workflow for public GitHub HTTPS repositories. Managed synchronization is a
separate operator action; app startup and questions do not fetch remote
changes. The application mounts repository data read-only.

[`core/scanner.py`](../../packages/python/src/rag_repo/core/scanner.py)
uses Git selection and ignore rules, reads supported UTF-8 text files, and
rejects unsafe or unusable candidates such as symlinks/reparse points,
oversized files and binary content. Secret filtering is heuristic: it can miss
secrets or reject harmless text and is not a complete security boundary.
Repository text is untrusted; the application does not execute it.

### Chunking and indexes

[`core/chunking.py`](../../packages/python/src/rag_repo/core/chunking.py)
creates bounded text chunks with repository-relative paths and one-based line
ranges. Current defaults are 1,000 characters with 200 characters of overlap;
these are character, not token, limits.

[`core/indexing.py`](../../packages/python/src/rag_repo/core/indexing.py)
creates normalized embeddings and a FAISS `IndexFlatIP` with JSON metadata.
Indexes are published as immutable generation directories with a `current`
pointer. A build stages a replacement and publishes the pointer only after
the new generation has been written and validated. Metadata binds an index to
its repository identity, embedding model and chunk settings.

Fast freshness checks use file-selection and filesystem metadata and do not
re-read all file contents; metadata-preserving edits can evade them. A manual
refresh rebuilds and scans source content. Index generations contain indexed
repository text and are trusted local state, not authenticated artifacts.
Do not load indexes supplied or modified by untrusted parties.

### Retrieval and citations

[`core/retrieval.py`](../../packages/python/src/rag_repo/core/retrieval.py)
supports Semantic, Keyword, Hybrid and bounded Iterative search. Hybrid uses
reciprocal-rank fusion rather than comparing raw scores. Multi-repository
search requires every repository in the selected scope to be available and
have a compatible, current index; it does not silently omit an unavailable
repository.

Retrieved excerpts retain source paths and line ranges. The API answer worker
uses them to construct answer context and validates citation identifiers;
Iterative additionally checks that model-provided quotations occur in the
specific cited excerpt. These checks do not prove relevance, factual support
or resistance to prompt injection. Inspect cited lines in the repository.
Detailed ranking and Iterative limits are in
[How RAG works](how-rag-works.md) and
[Iterative search](iterative-search.md).

## Cross-adapter boundaries

- The Streamlit and Avalonia applications talk to the authenticated API only. They have no
  direct repository, index, embedding or Ollama path.
- The API owns UI-side repository/index/model/answer orchestration and uses
  the shared core. API sessions and jobs are process-local; they are not
  durable or coordinated across multiple API workers.
- MCP independently calls the shared core for discovery and retrieval. It
  returns bounded indexed excerpts; it does not invoke answer generation.
- The browser's content is not sent directly to the API. Streamlit is the
  server-to-server API client.

See the [API guide](api.md) for request authentication and lifecycle
limitations, and the [Streamlit guide](frontends/streamlit.md) for client and
rendering behavior. The [separation specification](../plans/ui-api-separation-spec.md)
is a partially implemented plan with explicit deployment and model-verification
gaps; its proposed PNG remains a design proposal.

## Relevant tests

The source is tested by `tests/python/core`, `tests/python/api`,
`tests/python/mcp` and `tests/apps/streamlit`. These deterministic tests do
not establish Docker Desktop/Docker Engine Compose, Windows host credential or real-model
answer support. See [API verification status](api.md#verification-status-and-limitations)
and the [separation plan](../plans/ui-api-separation-spec.md) for current
known gaps.
