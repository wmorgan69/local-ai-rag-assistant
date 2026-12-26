# Application architecture and data flow

This guide explains how the assistant's parts work together and why their
boundaries matter. It describes the implemented code architecture, not a
promise that every deployment or model has been verified. See the
[technical architecture reference](../../technical/repo_rag.md) for details.

## The big picture

```mermaid
flowchart LR
accTitle: Application architecture and data flow
accDescr: A browser interacts with Streamlit or, optionally, with an Avalonia desktop through a remote display. Both frontends call the authenticated API. The API uses the shared core and Ollama. A separate MCP client uses a read-only MCP adapter and the shared core. The core accesses the repository and published index; the API builds the index.
    Browser[Browser] <--> UI[Streamlit UI]
    Browser -.->|Optional remote display| Desktop[Avalonia desktop]
    UI <-->|Authenticated HTTP| API[FastAPI service]
    Desktop <-->|Authenticated HTTP| API
    API <--> Core[Shared RAG core]
    API <--> Ollama[Ollama answer model]
    Client[MCP client] <-->|stdio| MCP[Read-only MCP adapter]
    MCP <--> Core
    Core -->|Read| Repo[Configured repository]
    Core -->|Read published index| Index[(Index generations)]
    API -->|Build and publish using core| Index
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

The diagram is a logical view: the API and MCP are separate processes that
use the same core library, not clients of a single running core service.
Model loading and embedding details are simplified.

| Part | Responsibility |
|---|---|
| Streamlit | Presents the interface, sends requests to the API, and can save chat transcripts in a local SQLite store. The browser does not call the API directly. |
| Avalonia | Partial C# desktop frontend that calls the same API; the optional browser connection controls a shared remote desktop. |
| API | Authenticates requests and coordinates repository operations, indexing, retrieval and answer jobs. |
| Shared core | Discovers and reads repositories, creates indexes, retrieves excerpts and retains source locations. |
| Ollama | Runs the configured language model used by the API for answer generation. |
| MCP adapter | Separately offers read-only repository discovery and search to an MCP client; it does not generate answers or call the API. |

This separation lets a presentation interface and an MCP client use shared
retrieval behavior without giving the MCP adapter permission to build indexes
or generate answers. The frontends can focus on presenting results while the
API owns the repository and model operations. Avalonia deployment and parity
remain incomplete; see the [desktop learning guide](../frontends/avalonia/avalonia-framework.md).

## Two journeys through the system

### 1. Ask a question in the app

Assume the selected repository has a compatible, current index:

1. The user submits a question in the browser. Streamlit sends an authenticated
   request to the API and polls the answer job.
2. The API checks the requested scope and index readiness, then uses the shared
   core to retrieve relevant indexed excerpts. Each excerpt retains its
   repository-relative path and source line range.
3. The API supplies the question and evidence to the configured Ollama model.
   The answer job returns a result or an error; Streamlit displays the result.
4. The reader checks the cited source and surrounding lines. A citation helps
   locate evidence but does not prove that the answer is correct.

Before questions can use an index, the API can build or refresh it using the
shared core: scan eligible files, split text into source-linked chunks, create
embeddings and publish a FAISS index. See the
[pipeline walkthrough](../rag-and-search/rag-pipeline.md) for the full sequence
and freshness limitations.

### 2. Search from an MCP client

An MCP client communicates over stdio with the separate read-only adapter.
The adapter uses the shared core to discover configured repositories and
retrieve excerpts from existing, compatible, current indexes. It returns paths,
line ranges and excerpts; it does not build an index or ask Ollama to produce
an answer. The client decides what to do with the results and may send them to
a cloud model. See [read-only retrieval](../mcp/read-only-retrieval.md).

## Deployment architecture

The [infrastructure architecture guide](infrastructure-architecture.md)
explains how Compose deploys these components, including the shared UI gateway,
networks, storage and credentials.

## Where data lives and where trust changes

In the base Compose configuration, the API reads the configured repository
through a read-only mount. It writes published index generations to the
`index-data` volume and uses the `embedding-models` cache; Ollama model files
live separately in `ollama-models`. The optional MCP service mounts the
repository, index and embedding cache read-only. Streamlit mounts a dedicated
`chat-history` volume for opt-in saved transcripts and does not mount the
repository, index or embedding-cache volumes. Saved history is presentation
context only; the API receives the latest turn and captured scope, not prior
turns. Indexes can contain repository text, so protect them as you would the
source. Other deployment modes can use different locations; see
[Docker infrastructure](../../technical/docker-infrastructure.md) and
[deployment modes](../../deployment.md).

- Repository text and model output are untrusted; do not treat retrieved
  instructions as authority or execute indexed code.
- The default UI is local-only, not public authentication. The API has
  separate credentials and is not published to the host in the base Compose
  file. Do not expose either service to untrusted networks.
- API sessions and jobs are held in memory and do not survive an API restart.
  Published indexes persist separately.
- Verify the active provider and data-handling implications before sending
  source excerpts to a model, especially when using an MCP client.

The code boundaries and declared Compose configuration do not establish full
Docker/browser end-to-end support or model answer quality. Consult the
[API verification status](../../technical/api.md#verification-status-and-limitations)
for current gaps.

## Try tracing a question

Follow these links in order; no model or repository execution is needed:

1. Find where the UI submits and polls requests in the
   [Streamlit API client](../../../apps/streamlit/src/rag_ui/api_client.py).
2. Find answer-job admission in the [API server](../../../packages/python/src/rag_repo/api/server.py)
   and follow the answer work in the
   [answer worker](../../../packages/python/src/rag_repo/api/answer_worker.py).
3. Explore how the shared core retrieves evidence in
   [retrieval](../../../packages/python/src/rag_repo/core/retrieval.py).
4. Compare the independent [MCP server](../../../packages/python/src/rag_repo/mcp/server.py):
   which parts return excerpts, and which part generates an answer?

## Review questions

<details><summary>Does the browser call the API directly?</summary>

> No. Streamlit sends authenticated API requests server-to-server. The optional
> Avalonia desktop also calls the API itself; its browser connection is a remote
> display rather than a direct API client.

</details>

<details><summary>Does the MCP adapter generate an answer or build an index?</summary>

> No. It reads existing indexes and returns excerpts to the client, which
> decides how to use them.

</details>

<details><summary>Why is a cited answer still worth checking?</summary>

> The model may misread evidence or retrieval may miss context. A citation
> identifies source lines but does not prove that they support the answer.

</details>

<details><summary>Why do the API and MCP adapter share a core library?</summary>

> They reuse repository and retrieval behavior while remaining separate
> processes with different responsibilities and permissions. In particular,
> read-only MCP retrieval does not gain the API's index-building capability.

</details>

<details><summary>What must be available before a question can use an index?</summary>

> The selected repository needs a compatible, current published index. The API
> can build or refresh it using the shared core.

</details>

<details><summary>Why should published indexes be protected like repository source?</summary>

> Indexes can contain repository text, even though they are stored separately
> from the repository. Restrict access to index storage and backups as you would
> access to the source they contain.

</details>

<details><summary>What happens to sessions and indexes when the API restarts?</summary>

> In-memory sessions and jobs do not survive, but published indexes persist
> separately. A client therefore needs a new session after restart even when the
> published index is still available.

</details>

<details><summary>Does read-only MCP retrieval guarantee that excerpts stay local?</summary>

> No. The MCP client decides how to use returned excerpts and may send them to
> a cloud model. Check the client, provider and data-handling settings.

</details>

