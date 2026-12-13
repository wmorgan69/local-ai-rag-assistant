# MCP integration specification

**Status:** Proposed; not implemented or verified. Tool names, schemas and
deployment choices below are a design for future work, not available commands.

## Goal

Make the assistant's indexed repository evidence available to VS Code chat
and other Model Context Protocol (MCP) clients without replacing the existing
Streamlit experience. A user should be able to ask a question in VS Code and
inspect the repository, path, line range and indexed excerpt behind a result.

The first version is a **read-only retrieval integration**, not a general
coding agent or an OpenAI-compatible model API. The client decides how to use
the evidence and which model generates its answer. VS Code's own editing tools
can make workspace changes, subject to that client's permissions and approvals.

See the [search modes specification](search-modes-spec.md) for existing
retrieval behavior and the [deployment guide](../deployment.md) for the
current local setup.

## Proposed experience

```text
VS Code chat or another MCP client
    |
    | MCP tool calls
    v
Repository Assistant MCP server
    |-- list_repositories: configured repositories and index status
    `-- search_repositories: ranked excerpts and source metadata
            |
            `-- existing repository indexes and retrieval logic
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

## Architecture and deployment

- Add a thin MCP adapter around shared repository discovery, index validation
  and retrieval services. Extract shared orchestration from the Streamlit path
  if needed instead of driving the UI or duplicating its safety checks.
- Reuse the configured repository scope and existing persistent indexes.
  Concurrent reads and index refreshes must not expose a partially written or
  inconsistent snapshot; define and test the coordination needed by the chosen
  process and storage arrangement.
- Prefer a local, client-launched **stdio** server for the first integration,
  subject to confirming how it accesses the existing container's repository
  mounts, indexes and embedding assets. A host process cannot assume it can
  see container paths or named volumes. Do not expose Ollama to the host merely
  to make retrieval work.
- Document one tested deployment and VS Code configuration during
  implementation, including startup, shutdown, readiness, missing indexes and
  troubleshooting. The stdio channel is reserved for MCP messages; diagnostics
  go to stderr without leaking source content or secrets.
- HTTP transport is a future option, not required for the first version. Any
  HTTP design must specify loopback binding, authentication, browser-origin and
  DNS-rebinding protections, and container port publishing before deployment;
  loopback alone is not an authentication mechanism.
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

A local MCP process runs with the permissions of its user. Use only configured
repository and index locations, keep repository mounts read-only, and do not
treat client tool approvals as a substitute for server-side access controls.
Any local user or process able to access a server or its data may be able to
read indexed content; define the transport's access boundary in setup guidance.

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
- Re-run relevant existing retrieval, indexing and Streamlit tests to check for
  regressions. Document exact results and any unverified client, model,
  transport or concurrency behavior.

## Open decisions

- Which supported deployment gives the stdio process safe access to the
  container-managed index and embedding cache without duplicating downloads?
- What response-size and concurrency limits are appropriate for representative
  repositories and local hardware?
- Should an eventual answer tool be exposed separately from search, and which
  client workflows actually need it?
