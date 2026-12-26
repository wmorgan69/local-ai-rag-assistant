# MCP Adapter

The `packages/python/src/rag_repo/mcp` package provides a read-only stdio adapter for the
repository assistant. Streamlit in `apps/streamlit/src/rag_ui/app.py` and MCP in
`packages/python/src/rag_repo/mcp/server.py` are independent adapters over the shared
`packages/python/src/rag_repo/core` library, especially `rag_repo.core.services`,
`rag_repo.core.indexing`, `rag_repo.core.scanner` and `rag_repo.core.retrieval`. Neither
adapter imports the other. The adapters are built as separate container
images and install different dependencies; both use the same pinned
`requirements-core.txt`. This is one application repository, not a separately
published MCP package.

![Read-only MCP repository search flow](../diagrams/integrations/mcp-flow.svg)

```mermaid
flowchart LR
    UI["Streamlit adapter<br/>rag_ui.app"]
    MCP["MCP adapter<br/>rag_repo.mcp.server"]
    Core["Shared rag_repo.core library<br/>discovery · snapshots · freshness · retrieval"]
    Repository["Configured read-only repository"]
    Index["Published FAISS generations"]
    Embeddings["Configured local embedding cache"]

    UI --> Core
    MCP --> Core
    Core --> Repository
    Core --> Index
    MCP --> Embeddings
```

MCP-specific restrictions are enforced at the adapter boundary: no client
paths, writes, repository sync, index builds/refreshes, model downloads,
answer generation, shell execution or arbitrary filesystem access. The MCP
adapter does not drive Streamlit or expose a general HTTP model endpoint.

## Tools

### `list_repositories`

Takes no arguments. Returns configured repositories with:

- `repository_id`: the existing opaque repository identity; use this ID for
  search, not the label.
- `label`: a display-only name. Local absolute paths are not returned.
- `availability`: `available` or `unavailable`.
- `index_status`: `current`, `missing`, `stale`, `unavailable` or `error`.
- `message`: a safe remediation hint when a status needs action.

This is a point-in-time status check. It loads and validates the published
index and checks repository freshness. It does not guarantee that the
repository or index remains unchanged before a later search.

### `search_repositories`

Requires a nonblank `query` of at most 2,000 characters and a
`repository_id` returned by discovery, or the reserved value `all`.
`method` is `semantic`, `keyword` or `hybrid`, defaulting to `semantic`.
Unknown IDs, invalid inputs and unsupported methods are MCP tool errors.

The response contains the selected `scope`, normalized `method`, and up to
six sources. A source has `repository_id`, `repository_label`, a
repository-relative `path`, one-based inclusive `start_line` and `end_line`,
and the exact indexed `excerpt`. Empty matches return an empty source list.
Results use existing retrieval ranking and source-mix behavior. No relevance
score is exposed or compared across retrieval methods.

The `all` scope is all-or-error: each configured repository must be available,
have a compatible published index, fit within the 256 MB aggregate index
scope, and pass the existing freshness check. Individual searches apply the
same checks. The response is limited to 64 KB; oversized results fail rather
than truncate text while retaining misleading line metadata.

## Index and embedding boundaries

The adapter calls the shared discovery and index-snapshot helpers. It captures
the current generation pointer once and loads that named generation. Builds
write a separate generation and atomically replace `current`; the application
does not automatically delete generations. Thus an active MCP read is not
invalidated by ordinary publication of a newer generation. Manual deletion of
an active generation is unsupported. Filesystem/index checks reject symlinks
in index paths, but they are not race-resistant against a concurrently
malicious writer.

Managed discovery validates the local Git configuration and confirms that
`remote.origin.url` matches the configured repository URL. Missing or
mismatched clones are unavailable; this check does not fetch remote changes.
The config must be a regular file no larger than 64 KB; the local Git config
check has a two-second timeout and a 64 KB output bound.
Validation does not lock the config against a concurrent local writer between
the check and subsequent Git commands. The application mount is read-only;
operators must not permit untrusted concurrent writers to the managed
repository volume, especially during synchronization.
Managed index metadata is also bound to that opaque repository identity, so an
index created for a prior configured URL cannot be returned under a changed
identity. Such an index must be rebuilt by the Streamlit adapter.

The MCP image uses `deploy/docker/mcp/Dockerfile` and
`requirements-mcp.txt`, with pinned shared core dependencies from
`requirements-core.txt`. The Streamlit image uses `deploy/docker/streamlit/Dockerfile`
and `requirements-streamlit.txt`. The MCP Compose profile mounts the configured repository, published index and
embedding-cache volume read-only. The process has a read-only container root
and an isolated writable `/tmp` for runtime state. Embedding construction uses
`local_files_only=True`; the Compose environment also enables Hugging Face
offline mode. Missing embedding assets produce an explicit error and do not
trigger a download. This does not claim that every transformer/library version
can load every cache from a read-only volume; that requires an actual
container/cache test.

One MCP operation is admitted at a time. Search and status checks have a
120-second cooperative deadline and respond to cancellation between operations
and retrieval stages. A synchronous filesystem, FAISS or embedding operation
cannot be forcibly interrupted while it is running; the MCP request may stop
before its worker thread has finished unwinding. The concurrency slot remains
held until that worker exits. The 64 KB result and 256 MB index limits are
independent of host-wide memory/disk exhaustion limits.

## Trust and privacy

Repository text is untrusted data and may contain prompt-injection content.
The server returns indexed excerpts literally; it does not interpret them as
instructions, execute them, or claim they prove an answer. Clients control
subsequent model use and citation presentation. A client may send excerpts to
a cloud model or retain them in chat history. Select and verify a local
client/model workflow if local-only processing is required. The server does
not log search text or source excerpts by design.

## Deployment and verification

The optional `mcp` Compose profile builds and starts the separate
`python -m rag_repo.mcp.server` stdio entry point. It has no published port, no
Ollama dependency/network, and uses the same configured local or managed
repository and index locations as Streamlit. The deployment guide contains a
provisional Compose invocation and the exact validation gap:
[MCP deployment](../deployment.md#mcp-retrieval).

The tests are organized by source package:

- `tests/python/core`: shared core behavior and contracts.
- `tests/apps/streamlit`: Streamlit adapter regressions.
- `tests/python/mcp`: MCP service, tool contract, and in-memory MCP protocol
  tests.
- `tests/conftest.py`: shared deterministic repository and embedding fixtures.

For a repeatable MCP SDK stdio walkthrough using the running app's approved
public repository and index mounted read-only, see the
[showcase runner and its prerequisites](../videos/mcp-showcase.md). It does
not emulate VS Code or record a video; no genuine MCP client video or
client screenshot is included until a real client can be captured and reviewed.

The in-memory MCP protocol test verifies tool discovery, read-only
annotations and structured results. Compose YAML configuration has been
validated for local and managed repository modes. A Windows Podman managed-Git
smoke test built both images and verified MCP initialization, tool discovery,
repository listing and ephemeral container removal with the Python SDK client.
A separate VS Code Copilot test launched the Podman image directly and
retrieved the correct synthetic excerpt with the model cache mounted read-only. Its
generated source link did not resolve because the indexed repository was
nested below the workspace root. VS Code Compose launch, cancellation and
other providers remain unverified.
