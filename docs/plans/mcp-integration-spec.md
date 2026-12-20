# MCP integration specification

**Status:** First-version read-only tools implemented and validation complete
for the tested configurations. Other engines, configurations and Compose-based
client launch remain unverified; see
[deployment status](../deployment.md#mcp-retrieval).

**First recorded in Git:** 2026-12-13

**Implementation first recorded:** 2026-12-15, first-version read-only tools.

## Goal

Make the assistant's indexed repository evidence available to VS Code chat
and other Model Context Protocol (MCP) clients without replacing the existing
Streamlit experience. A user should be able to ask a question in VS Code and
inspect the repository, path, line range and indexed excerpt behind a result.

The first version is a **read-only retrieval integration**, not a general
coding agent or an OpenAI-compatible model API. The client decides how to use
the evidence and which model generates its answer. VS Code's own editing tools
can make workspace changes, subject to that client's permissions and approvals.

The implementation adds `list_repositories` and `search_repositories` as
stdio tools in `packages/python/src/rag_repo/mcp/server.py`. `packages/python/src/rag_repo/core` is the shared library
for discovery, indexing, snapshots, freshness and retrieval. The independent
adapters are `apps/streamlit/src/rag_ui` (Streamlit) and
`packages/python/src/rag_repo/mcp` (MCP); neither
imports the other. They use separate images and dependency files with the same
pinned `requirements-core.txt`, in one application repository rather than a
separately distributed MCP package. The MCP boundary applies read-only
restrictions. The bounded implementation uses one concurrent MCP operation, a
120-second cooperative deadline, a 256 MB aggregate index-scope limit and a
64 KB serialized result limit. Retrieval returns at most six sources and
retains the existing source-mix policy. Synchronous filesystem, FAISS and
embedding operations cannot be interrupted mid-call. Index generations are
immutable and are not automatically deleted, so the server pins a generation
before loading it while refresh publishes a new pointer. MCP embeddings
require locally cached assets and explicitly disable downloads. A Windows
Podman managed-Git smoke test verified MCP startup, discovery and listing. A
separate VS Code Copilot test searched an isolated synthetic repository through
the Podman image, but its generated relative source link did not resolve from
the parent workspace.

See the [search modes specification](search-modes-spec.md) for existing
retrieval behavior and the [deployment guide](../deployment.md) for the
current local setup.

## Proposed experience

```mermaid
sequenceDiagram
    actor User
    participant Client as VS Code or other MCP client
    participant Server as MCP server
    participant Index as Published repository indexes
    User->>Client: Ask a question
    Client->>Server: list_repositories
    Server->>Index: Check configured repositories and index status
    Index-->>Server: Index state
    Server-->>Client: Repository IDs and status
    Client->>Server: search_repositories(query, repository_id, method)
    Server->>Index: Validate freshness and retrieve evidence
    alt Indexes and retrieval available
        Index-->>Server: Ranked indexed excerpts
        Server-->>Client: Excerpts with repository, path and lines
        Client-->>User: Answer and citations as supported by client
    else Missing, stale, unavailable or incompatible
        Server-->>Client: Explicit actionable MCP error
        Client-->>User: Report error
    end
```

For example, the client discovers a configured repository, calls
`search_repositories` with a question and its repository ID, and receives
ranked source excerpts. It can use those excerpts in an answer and present
their paths and line ranges for the user to verify. Tool use and citation
presentation are controlled by the client and are not guaranteed by the server.

The server does not build or refresh indexes, sync Git repositories, download
models, generate answers, or edit files in response to MCP calls. Users
continue to manage indexes using the existing application workflow. A missing
index is an explicit MCP error even though selecting an individual repository
in the Streamlit UI can build one automatically.

## Tool contract

Use the MCP SDK's tool input and structured result conventions; the following
fields describe the intended application contract rather than a complete MCP
wire message. Mark tools read-only in their MCP annotations, but do not rely on
annotations as a security boundary.

### `list_repositories`

- Takes no arguments and returns a bounded list of configured repository IDs,
  display labels, availability and index states: `current`, `missing`, `stale`,
  `unavailable`, or `error`.
- Repository IDs are opaque, derived from the application's existing
  repository identity, and used for selection. Labels are for display only;
  never select by label or accept an arbitrary path. IDs may change if local
  repository configuration or location changes.
- Report a check failure as `error` with a safe, actionable explanation rather
  than claiming the index is current. Do not return absolute host or container
  paths, credentials, repository content or internal tracebacks.
- Status is a point-in-time observation, not a guarantee that the index is
  still current when a later search runs.

### `search_repositories`

| Input | Requirement |
|---|---|
| `query` | Nonblank question or search text, at most 2,000 characters. |
| `repository_id` | A currently configured opaque ID, or the reserved value `all` for all configured repositories. Required even for a single repository. |
| `method` | `semantic`, `keyword`, or `hybrid`; defaults to `semantic`. |

Reject unknown IDs, invalid inputs and unsupported methods. Reserve `all` so
it cannot collide with a repository ID. Iterative search and its model-driven
planning are out of scope for the first version.

Return the selected scope and method with up to six ranked sources. Each source
contains the repository ID and label, repository-relative path, one-based
inclusive start and end line numbers, and the indexed excerpt. Preserve the
actual indexed text and its provenance; do not fabricate citations or imply
that a result is relevant or supports a claim. Excerpts may omit wider context
or contain incomplete lines. A valid search with no matches returns an empty
sources list.

Use the existing retrieval and source-selection behavior, including global
ranking for `all` and the existing bounded documentation/code preference. Do
not invent comparable relevance scores across different methods. Preserve
scanner exclusions, embedding compatibility and index freshness checks. For
`all`, every configured repository must be available and have a valid,
current index; otherwise fail the entire search rather than silently searching
a subset. Check freshness for an individual repository too. An index can
change after the check, and current metadata checks can miss changes that
preserve selected file metadata; neither check proves the source is unchanged.

Use a bounded response size and concurrency limit chosen and documented during
implementation. Do not silently truncate an excerpt while retaining line
metadata that implies the full excerpt was returned; report a limit error
instead or define and test explicit truncation metadata before implementing it.
Unknown repositories, missing or stale indexes, incompatible indexes,
unavailable embeddings, resource limits and unexpected operational failures
must produce explicit MCP errors with actionable messages, not empty results
or fallback search modes. Handle cancellation and timeouts explicitly; an
in-progress synchronous operation may not stop immediately.

## Implemented architecture and deployment

The local Compose architecture provides an optional, client-launched MCP
service. Podman startup and discovery were smoke-tested. A separate direct
Podman launch from VS Code returned synthetic evidence; Compose launch from
VS Code and reliable source-link mapping remain unverified.

```mermaid
flowchart LR
    Browser["Browser<br/>localhost:8501"]
    Client["VS Code or other MCP client"]
    Repo["Git repository<br/>local mount or managed clone"]

    subgraph Compose["LOCAL DOCKER / PODMAN COMPOSE"]
        App["Streamlit image<br/>rag_ui + API client"]
        MCP["MCP image<br/>rag_repo.core + rag_repo.mcp<br/>optional mcp profile"]
        Ollama["Ollama<br/>no host-published API"]
        Index["Persistent index data<br/>published FAISS generations"]
        Cache["Persistent embedding model cache"]
        Models["Persistent Ollama model volume"]

        App -->|"Private network"| Ollama
        App -->|"Build or refresh"| Index
        Index -->|"Read published generation"| MCP
        Cache -->|"Embedding assets"| App
        Cache -->|"Cached embedding assets"| MCP
        Models --> Ollama
    end

    Browser -->|"Loopback HTTP"| App
    Client <-->|"Client-launched MCP over stdio<br/>no MCP port published"| MCP
    Repo -->|"Read-only mount"| App
    Repo -->|"Read-only mount"| MCP
```

The Streamlit and MCP adapters use separate images and dependency files, but
share the `rag_repo.core` implementation and pinned `requirements-core.txt`.
Neither adapter depends on the other. They use the same configured repository
scope and published index volumes. The diagram does not imply a new shared
HTTP API, an MCP-to-Ollama connection, or that a model is loaded automatically.
The client chooses how to generate answers and may send returned evidence to a
cloud model.

- Keep Streamlit and MCP as separate adapters over shared `rag_repo.core`
  discovery, indexing, validation, contracts and retrieval modules. Neither
  adapter imports the other, and each enforces its own boundary. Tests follow
  the package split in `tests/python/core`, `tests/apps/streamlit` and
  `tests/python/mcp`.
- Add an optional `mcp` Compose service behind an `mcp` profile, using its
  own image with the same pinned shared-core dependencies and a dedicated MCP
  entry point. The client launches an attached container for its session over **stdio**; it is not a continuously
  running HTTP service. Preserve Streamlit startup when the profile is unused,
  and do not start Ollama merely for MCP retrieval or publish an MCP port.
- Mount the same configured repository scope read-only for local and managed
  Git modes, and expose published index data read-only to MCP. The shared
  snapshot helper pins the published generation; atomic publication of a new
  pointer does not remove an existing generation, and automatic cleanup is not
  implemented. Manually deleting a generation while it may be read is
  unsupported. This filesystem lifecycle has unit coverage, but containerized
  concurrent refresh/read behavior has not been runtime-tested.
- Reuse existing embedding assets without requiring a second download.
  `local_files_only=True` and offline mode prevent MCP-triggered downloads;
  unavailable assets produce an explicit error. The container uses an isolated
  writable `/tmp` while the configured cache mount is read-only. Actual
  read-only-cache loading still needs container runtime verification. Do not
  expose Ollama to the host merely to make retrieval work.
- Document local and managed repository configuration, startup, shutdown,
  readiness, missing indexes and troubleshooting. A managed-Git Podman Compose
  smoke test completed stdio initialization, discovery and repository listing;
  broader provider lifecycle, signal handling and a VS Code Compose launch
  remain unverified. A separate VS Code client test used a directly launched
  Podman image, but its generated link did not resolve from a parent workspace.
  Standard output is reserved for MCP messages; the server does not print
  application status or progress there.
- HTTP transport is a future option, not required for the first version. The
  [HTTP transport specification](mcp-http-transport-spec.md) describes the
  proposed boundaries and open decisions; loopback alone is not authentication.
- Pin any new dependencies and preserve the existing Streamlit behavior.
  Initial downloads may require network access, and local availability of
  cached embeddings must be verified rather than assumed.

## Trust and privacy

Repository content and tool inputs are untrusted. Return excerpts as data, not
instructions, and describe this boundary in the tool documentation. Prompt
injection can still influence a client model; source citations do not prove
correctness or eliminate that risk. Do not execute indexed code, accept
client-supplied filesystem paths, follow repository symlinks, expose excluded
files, or silently suppress scan and index errors.

Index data and returned excerpts can be sensitive. A local MCP server does
**not** ensure end-to-end privacy: a client may send tool output to its chosen
cloud model or retain it in chat history. Document this before users connect,
and advise selecting and verifying a local client/model workflow when local-only
processing is required. Avoid logging queries, source text or credentials by
default; disclose metadata and operational logging that remains.

The client-launched container and its launcher have access determined by their
user, container engine and mounted data. Use only configured repository and
index locations, keep repository mounts read-only, and do not treat client tool
approvals as a substitute for server-side access controls. Any local user or
process able to access a server or its data may be able to read indexed content;
define the transport's access boundary in setup guidance.

## Future tools

An optional answer-generation tool could reuse the existing grounded-answer
pipeline, but would need its own model selection, timeout, citation and error
contract. It must not be mistaken for a general-purpose model endpoint.

File creation or modification is explicitly **not** authorized by this
specification. Before adding write-capable tools, produce a separate design
covering explicit opt-in, a user-selected writable workspace distinct from the
read-only indexed mount, path containment and symlink/race defenses, previews
and confirmation, overwrite/conflict handling, auditability, cancellation and
failure behavior. Client approval alone cannot enforce these boundaries.
Shell execution, arbitrary commands and executing repository code are not
implied by future file-writing support.

## Verification and acceptance

- Test valid inputs, invalid and unknown IDs, duplicate labels, query bounds,
  unsupported methods, empty results and result ordering and limits.
- Test that returned excerpts and line ranges correspond to the indexed
  sources, including multi-repository results and incomplete lines.
- Test missing, stale, unavailable and incompatible indexes; check that `all`
  fails rather than returning a partial scope. Exercise status check errors,
  embedding failures, cancellation, limits and concurrent refresh behavior.
- Test that excluded files and symlink targets cannot be returned, tools cannot
  accept arbitrary paths, and no search triggers indexing, sync or file writes.
- Exercise the MCP protocol with a real client and verify startup, discovery,
  tool calls, errors and shutdown. Separately perform a manual VS Code smoke
  test and check citation usability; automated protocol tests alone do not
  establish the VS Code experience.
- Test the optional Compose profile with local and managed repositories,
  read-only mounts, cached and missing embedding assets, clean stdout, and
  client disconnect and cancellation. Verify that Streamlit starts unchanged
  without the profile and that MCP publishes no host port.
- Re-run relevant existing retrieval, indexing and Streamlit tests to check for
  regressions. Document exact results and any unverified client, model,
  transport or concurrency behavior.

## Open decisions and unverified behavior

- How will generation cleanup be coordinated if automatic deletion is added?
  The current application retains generations and the MCP server pins its
  selected immutable generation; containerized read-only-cache operation still
  needs runtime validation.
- Which Docker and Podman Compose launchers preserve clean stdio and reliably
  stop the client-launched service when the client exits?
- Are the selected 64 KB response, one-operation concurrency, 120-second
  cooperative timeout and 256 MB index-scope limits appropriate for
  representative repositories and hardware?
- Should an eventual answer tool be exposed separately from search, and which
  client workflows actually need it?
