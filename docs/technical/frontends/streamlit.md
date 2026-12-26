# Streamlit frontend and API client

The Streamlit presentation adapter lives in
[`apps/streamlit/src/rag_ui`](../../../apps/streamlit/src/rag_ui/). It keeps
presentation and Streamlit-session orchestration separate from repository
scanning, indexing, retrieval and Ollama requests, which are handled by the
authenticated API.

![Current implementation architecture showing the Streamlit-to-API boundary and independent MCP adapter.](../../diagrams/architecture/rag-flow.svg)

For the implemented HTTP contract, lifecycle, security boundaries and
verification limits, see the [API guide](../api.md). This page records the
adapter and rendering responsibilities; it does not repeat the UX concepts in
the [UX reference](../../ux/README.md) or
[Streamlit UX notes](../../ux/frontends/streamlit/README.md).

## Configuration and request path

The app requires:

- `RAG_API_URL`: API base URL (`http://` or `https://`).
- `RAG_API_TOKEN_FILE`: restricted client-token file, or
  `RAG_API_CLIENT_TOKEN` for direct local development. Do not commit or embed
  a token.

If `RAG_API_URL` is absent, the app displays a configuration error and stops;
there is no direct-backend fallback. In Compose, the app uses
`http://api:8000` and a read-only token file at
`/run/secrets/streamlit_api_token`.

[`api_client.py`](../../../apps/streamlit/src/rag_ui/api_client.py) sends
server-to-server HTTP requests. It creates a short-lived API session, then
sends the client token plus `X-Session-ID` and `X-Session-Credential` for
session-bound operations. The browser communicates with Streamlit, not the
API. The client stores its API session in the current Streamlit session state,
uses strict JSON parsing, rejects responses larger than 1 MiB and disables
environment-proxy inheritance in its HTTP client. A changed token file can be
reloaded after an authentication failure; invalid/expired session credentials
cause the client to create a replacement session.

Streamlit reads repository labels and statuses from the API, not repository
paths. It submits answer, index-build and model-load jobs, polls job state and
progress, and sends cancellation requests. Its session state keeps UI choices,
displayed results and its own job references. Answer submission captures the
selected mode, context/repository, model and question; later control changes
do not rewrite a displayed result's attribution. API-side ownership prevents
it from retrieving another session's job by ID. The API owns shared work and
resource limits; the UI's job state does not make operations durable.

### Answer request sequence

The browser submits the question to Streamlit; the Streamlit server uses its API
client to create or reuse an API session, submit the job and poll for its
result. The browser does not call the API directly.

```mermaid
sequenceDiagram
    accTitle: Streamlit answer job sequence
    accDescr: During initialization, Streamlit creates or reuses an authenticated API session. On question submission, the Streamlit server submits an answer job with session credentials, stores its job ID in session state, polls until the job is terminal, and renders the answer and sources. The browser does not call the API directly.
    actor User
    participant Browser
    participant Streamlit
    participant Client as Streamlit API client
    participant API as Authenticated Python API
    participant Worker as API answer worker
    Streamlit->>Client: ensure_session()
    opt No API session is cached
        Client->>API: POST /v1/sessions (client bearer token)
        API-->>Client: Session ID and session credential
    end
    User->>Browser: Submit question
    Browser->>Streamlit: Question submission triggers rerun
    Streamlit->>Client: start_answer(question, scope, model, method)
    Client->>API: POST /v1/answer-jobs (bearer and session headers)
    API->>Worker: Queue answer job
    API-->>Client: Job ID and initial state
    Client-->>Streamlit: Job reference
    Streamlit->>Streamlit: Store job reference in session state
    par API answer work
        Worker->>API: Update progress and store terminal result
    and Streamlit polls
        loop While the job is active
            Streamlit->>Client: Poll job status
            Client->>API: GET /v1/jobs/{job_id} (bearer and session headers)
            API-->>Client: Current state, progress, or terminal result
            Client-->>Streamlit: Job status or result
        end
    end
    Streamlit-->>Browser: Render progress, answer, citations and sources
```

## Presentation and rendering

The app presents repository/index readiness, configured model availability,
search-and-answer mode selection, question submission, answer state, timing,
errors and retrieved source excerpts. It supports Semantic, Keyword, Hybrid,
Iterative and experimental Agent answer modes. One Agent defaults to
repository-free context, and can use one or All repositories with current
indexes. Scoped Agent uses bounded Hybrid search
and inspection plus validated display actions associated with selected
evidence. Selected context and retrieval readiness are separate. Repository-free
Agent remains display-only and does not require repository selection or
index readiness. Answer/index/model work is performed by API jobs; the UI does
not load the embedding model, read FAISS files or make Ollama requests.
Mode-specific **Example prompts** populate an editable question without
submitting it; choosing one replaces the current draft. The answer-model
selector sits below the question in the pinned composer; loading, rechecking
and model status remain in the sidebar.

Terminal jobs are recorded once as captured chat turns, including failures and
cancellations. The latest 20 turns are retained in Streamlit session state, with
a removal notice. **Save chat** explicitly persists a transcript in a local
SQLite database; later turns update that saved chat automatically. The store
allows 50 chats, 20 turns and 2 MiB per chat, with no automatic eviction or
age-based expiry. Saved content includes questions, answers and cited excerpts.
It is shared by all browser sessions accessing this unauthenticated,
single-trusted-user local app, restricted to the local app account where the
platform supports file permissions, and not encrypted. Compose stores it in
the dedicated `chat-history` volume. History is never added to API prompts;
reopening a transcript is for display only. Individual deletion,
confirmed clear-history and unreadable-store recovery controls are available,
and storage failures are shown. Each turn owns its answer display state and
Mermaid preview caches. **New chat** clears the current transcript, draft and
answer/error display state without deleting saved conversations or changing
selected controls, and is disabled during answer/index operations or until
unsaved changes are explicitly confirmed for discard.
PNG previews share a 32 MiB aggregate budget, including active Agent output;
omitted previews are labeled and their source remains available. Scope/index
discard does not retain the affected partial display content. Live activity
renders in the active assistant turn, outside the public `st.bottom` composer.

Agent shows one **Agent activity** timeline with collapsed
step details, stop reason, and model-decision/tool counts. Agent's code and
Mermaid display actions appear in the timeline, while their generated content
remains visible separately under **Agent output**. For scoped Agent,
display actions carry evidence IDs selected from the job's bounded search and
inspection results. An insufficient-evidence finish after a display action
fails with partial activity so provenance is not lost. Failed or cancelled
Agent requests retain the timeline and clearly labeled partial output.

The UX reference describes layout goals, controls and responsive behavior.
Current interface behavior can change with Streamlit, and CSS selectors in
`app.py` depend on Streamlit's rendered DOM; keep browser tests aligned when
that dependency changes.

Answer markdown is rendered with a CommonMark parser configured to disable raw
HTML, links, images, autolinking and reference links before passing the result
to Streamlit's HTML renderer. Fenced code in answers is displayed, not executed
or saved. Agent answers are explicitly labeled model-generated, unverified
and not repository-grounded when no repository is selected, with no repository
sources or uncited-answer warning. Scoped Agent remains model-generated and
unverified; its validated display events retain their selected evidence
associations. Retrieved source text and exact quotations are shown as code,
not interpreted as markup. Complete Mermaid fences in Agent answers and retrieved
source excerpts may be sent to the authenticated API for a PNG preview, with
at most three previews per answer and generated diagrams first. Agent also
shows source from validated `show_mermaid` actions, previewing up to three
diagrams separately; only repository-free finish disallows fenced code. Results are reused
within the session while the same diagrams remain displayed; failed previews
can be retried explicitly. Sources containing diagrams are marked in their
collapsed headers, including when the preview limit has been reached; each
preview appears inside its source. Generated diagrams are marked unverified
and their source remains visible, including on failure.
Default Compose includes the isolated renderer; see the
[deployment guide](../../deployment.md#mermaid-renderer) for its limitations.

The display distinguishes the model's explanation from source excerpts and
shows attribution, citation warnings and method-specific details. Citation
presence, quotation matching and model assessments do not independently prove
that an answer is relevant or correct; users should inspect the cited source.

## Related documentation and tests

- [Current implementation architecture](../repo_rag.md)
- [HTTP API contract and limits](../api.md)
- [Streamlit UX concepts](../../ux/frontends/streamlit/README.md)
- [Streamlit app and client tests](../../../tests/apps/streamlit/)
- [UI/API separation proposal and verification status](../../plans/ui-api-separation-spec.md)

The proposal's image remains a clearly labeled future-oriented design; it
should not be used as evidence that a native desktop client has been
implemented.
