# Application architecture and data flow

This guide explains how the assistant's parts work together and why their
boundaries matter. It describes the implemented code architecture, not a
promise that every deployment or model has been verified. See the
[technical architecture reference](../../technical/repo_rag.md) for details.

## The big picture

```mermaid
flowchart LR
accTitle: Application architecture and data flow
accDescr: A browser interacts with Streamlit, which calls the authenticated API. The API uses the shared core and Ollama. A separate MCP client uses a read-only MCP adapter and the shared core. The core accesses the repository and published index; the API builds the index.
    Browser[Browser] <--> UI[Streamlit UI]
    UI <-->|Authenticated HTTP| API[FastAPI service]
    API <--> Core[Shared RAG core]
    API <--> Ollama[Ollama answer model]
    Client[MCP client] <-->|stdio| MCP[Read-only MCP adapter]
    MCP <--> Core
    Core -->|Read| Repo[Configured repository]
    Core -->|Read published index| Index[(Index generations)]
    API -->|Build and publish using core| Index
```

The diagram is a logical view: the API and MCP are separate processes that
use the same core library, not clients of a single running core service.
Model loading and embedding details are simplified.

| Part | Responsibility |
|---|---|
| Streamlit | Presents the interface and sends requests to the API. The browser does not call the API directly. |
| API | Authenticates requests and coordinates repository operations, indexing, retrieval and answer jobs. |
| Shared core | Discovers and reads repositories, creates indexes, retrieves excerpts and retains source locations. |
| Ollama | Runs the configured language model used by the API for answer generation. |
| MCP adapter | Separately offers read-only repository discovery and search to an MCP client; it does not generate answers or call the API. |

This separation lets a presentation interface and an MCP client use shared
retrieval behavior without giving the MCP adapter permission to build indexes
or generate answers. Streamlit can focus on presenting results while the API
owns the repository and model operations.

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
repository, index and embedding cache read-only. Streamlit does not mount these
data volumes. Indexes can contain repository text, so protect them as you would
the source. Other deployment modes can use different locations; see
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

<div>
<strong>1. Does the browser call the API directly?</strong>
<details><summary aria-label="Show answer to question 1: Does the browser call the API directly?" title="Show answer to question 1: Does the browser call the API directly?">&#8203;</summary>

No. Streamlit sends authenticated API requests server-to-server.

</details>
</div>

<div>
<strong>2. Does the MCP adapter generate an answer or build an index?</strong>
<details><summary aria-label="Show answer to question 2: Does the MCP adapter generate an answer or build an index?" title="Show answer to question 2: Does the MCP adapter generate an answer or build an index?">&#8203;</summary>

No. It reads existing indexes and returns excerpts to the client, which
decides how to use them.

</details>
</div>

<div>
<strong>3. Why is a cited answer still worth checking?</strong>
<details><summary aria-label="Show answer to question 3: Why is a cited answer still worth checking?" title="Show answer to question 3: Why is a cited answer still worth checking?">&#8203;</summary>

The model may misread evidence or retrieval may miss context. A citation
identifies source lines but does not prove that they support the answer.

</details>
</div>

<div>
<strong>4. Why do the API and MCP adapter share a core library?</strong>
<details><summary aria-label="Show answer to question 4: Why do the API and MCP adapter share a core library?" title="Show answer to question 4: Why do the API and MCP adapter share a core library?">&#8203;</summary>

They reuse repository and retrieval behavior while remaining separate
processes with different responsibilities and permissions.

</details>
</div>

<div>
<strong>5. What must be available before a question can use an index?</strong>
<details><summary aria-label="Show answer to question 5: What must be available before a question can use an index?" title="Show answer to question 5: What must be available before a question can use an index?">&#8203;</summary>

The selected repository needs a compatible, current published index. The API
can build or refresh it using the shared core.

</details>
</div>

<div>
<strong>6. Why should published indexes be protected like repository source?</strong>
<details><summary aria-label="Show answer to question 6: Why should published indexes be protected like repository source?" title="Show answer to question 6: Why should published indexes be protected like repository source?">&#8203;</summary>

Indexes can contain repository text, even though they are stored separately
from the repository.

</details>
</div>

<div>
<strong>7. What happens to sessions and indexes when the API restarts?</strong>
<details><summary aria-label="Show answer to question 7: What happens to sessions and indexes when the API restarts?" title="Show answer to question 7: What happens to sessions and indexes when the API restarts?">&#8203;</summary>

In-memory sessions and jobs do not survive, but published indexes persist
separately.

</details>
</div>

<div>
<strong>8. Does read-only MCP retrieval guarantee that excerpts stay local?</strong>
<details><summary aria-label="Show answer to question 8: Does read-only MCP retrieval guarantee that excerpts stay local?" title="Show answer to question 8: Does read-only MCP retrieval guarantee that excerpts stay local?">&#8203;</summary>

No. The MCP client decides how to use returned excerpts and may send them to
a cloud model. Check the client, provider and data-handling settings.

</details>
</div>

