# UI and RAG API separation specification

**Status:** Initial proposal for review; not implemented or verified. Endpoint
names and deployment arrangements below describe a proposed contract, not
currently available functionality.

**Created:** 2026-12-18

**Implementation:** Not implemented.

## Goal

Separate the Streamlit presentation from repository, indexing, retrieval and
answer-generation workflows. Provide a local HTTP API so future frontends can
use those workflows without importing Python code or reimplementing RAG.
Preserve the current Streamlit experience, repository protections and citation
behavior.

Future desktop clients may be written in C#, C++ or Rust. Building a second
frontend, choosing its toolkit and requiring pixel-identical rendering are
outside this proposal.

## Existing boundaries

The current [Streamlit app](../../src/repo_rag/app.py) directly manages
repository and index state, index builds, model status and loading, and
session-specific UI behavior. Its
[answer worker](../../src/repo_rag/answer_worker.py) runs retrieval and
generation with progress and cooperative cancellation.
[Shared services](../../src/repo_core/services.py) already provide repository
discovery, index snapshots and retrieval.

The separate [MCP adapter](../../src/repo_mcp/server.py) already uses the
shared core. It exposes read-only stdio discovery and search, not index builds
or answer generation. **Keep MCP unchanged:** do not change its tools, wire
contract, transport, permissions, deployment or require it to call the new
HTTP API. Existing shared core contracts and published indexes must remain
compatible. Any shared-core refactoring must preserve MCP behavior.

## Proposed architecture and scope

![Illustration of the proposed UI, local API and storage layers, with the
existing MCP adapter connecting independently to the shared RAG core.](../diagrams/ui-api-separation-proposed.png)

The illustration is a visual overview. The diagram and requirements below
define the proposed boundaries; native desktop access is future or opt-in.

```mermaid
flowchart LR
    Browser["Browser"]
    UI["Streamlit frontend"]
    Desktop["Future desktop frontend<br/>not in this scope"]
    API["Local HTTP API"]
    Services["UI-independent application services<br/>jobs, indexing, models, answers"]
    Core["Shared repo_core"]
    MCP["Existing read-only MCP adapter"]
    Repo["Configured repositories<br/>read-only"]
    Index["Published index generations"]
    Ollama["Private Ollama service"]

    Browser --> UI
    UI --> API
    Desktop -.->|"future"| API
    API --> Services
    Services --> Core
    Services --> Ollama
    Core --> Repo
    Core --> Index
    MCP --> Core
```

- Move workflow orchestration and resource ownership out of Streamlit into
  UI-independent services. Reuse the existing core and answer behavior rather
  than introducing a second RAG implementation.
- Streamlit owns presentation and per-session choices; it calls the API
  server-to-server. It no longer reads repository or index files, invokes
  Ollama, or performs RAG operations directly.
- The API owns validation, job management, index operations, model access and
  serialization. Its process owns embeddings and other backend resources.
- Continue explicit managed-repository synchronization through its existing
  separate workflow; API requests do not fetch or sync repositories.
- Do not add a direct browser-to-API client, remote hosting, multi-user access,
  a general-purpose Ollama proxy or arbitrary filesystem access in this phase.

The implementation must define safe coordination between API operations and
existing MCP readers. A process-local lock is not a cross-process lock:
support one authorized API writer initially, or provide and test appropriate
cross-process coordination before allowing more than one. Preserve immutable
index generations, atomic publication and existing freshness checks. Do not
assume an active MCP read is invalidated when a new generation is published.

## Functional requirements

### Repositories and indexes

- Discover the configured local or managed repository scope and return opaque
  repository IDs, display labels, availability and index state. Do not accept
  client-supplied repository paths. A status is a point-in-time observation,
  not a guarantee of freshness at question time.
- Support an individual repository and the existing all-repositories scope.
  All remains all-or-error: every configured repository must be available and
  have a compatible, current index; do not silently search a subset.
- Provide index build and refresh operations for an individual repository,
  including scan, embedding and saving progress, skipped-file warnings,
  index metadata and incremental-refresh summaries. Preserve existing
  scanner exclusions, symlink restrictions, size limits and index compatibility
  checks. A failed build must not replace the last usable published index.
- Preserve the Streamlit behavior of starting a missing index build when an
  individual repository is selected. This is a frontend action calling the
  API, not a side effect of a status request. All does not build indexes.
- Preserve pinned-generation behavior during an answer and the current
  treatment of changed scope or generations: request cancellation and discard
  an obsolete result rather than presenting it for a different selection.

### Model operations

- Report configured answer models, installation readiness, errors and
  last-checked Ollama-reported allocation. Preserve configured-model
  filtering and the existing default and alias matching.
- Provide explicit recheck and load actions. Recheck does not load a model;
  load does not download one, can unload another and does not guarantee GPU
  allocation. A timed-out load may still complete.
- Accept only a configured model, not an arbitrary model-server URL. Capture
  the model selected when an answer is submitted. Changing answer models does
  not rebuild or invalidate the embedding index, and failures do not silently
  select another model.

### Answers and evidence

- Accept a bounded question, repository scope, configured model and one of
  Semantic, Keyword, Hybrid or Iterative. Preserve existing defaults, search
  behavior, iterative budgets, freshness checks and insufficient-evidence
  behavior.
- Return the original request attribution, answer text, warnings, search
  details and timing breakdown. Return each source with its repository ID and
  label, repository-relative path, one-based inclusive line range and indexed
  excerpt. Include citation/evidence associations and incomplete-line warnings
  needed by the existing UI. Do not fabricate citations or imply that a
  matching excerpt proves a claim.
- Keep timing phases distinguishable, including repository checking,
  retrieval, model response and total. Expose live phase and elapsed time
  without relying on process-local monotonic timestamps being meaningful to a
  client.
- Treat retrieved text and model output as untrusted. Preserve safe rendering
  and existing local Mermaid preview behavior in Streamlit; a client must not
  execute retrieved code or treat diagrams as trusted content.

## Proposed API contract

Use FastAPI with Pydantic validation, versioned JSON HTTP endpoints, a
machine-readable OpenAPI schema and human-readable examples. Start with
`/v1`: permit backward-compatible additions within that version and introduce a
new version for breaking changes. The following resource outline is
illustrative; final route names and exact schemas require review before
implementation. Native desktop clients must be able to use standard HTTP and
JSON without a Python SDK.

| Operation | Proposed resource |
|---|---|
| Create a client-bound session | `POST /v1/sessions` |
| Discover repositories and index state | `GET /v1/repositories` |
| Start an individual index build or refresh | `POST /v1/repositories/{id}/index-jobs` |
| List configured models and readiness | `GET /v1/models` |
| Explicitly recheck model status or load a model | `POST /v1/model-checks`, `POST /v1/model-load-jobs` |
| Start an answer | `POST /v1/answer-jobs` |
| Read progress and result | `GET /v1/jobs/{id}` |
| Request cancellation | `POST /v1/jobs/{id}/cancel` |

Define request and response schemas, allowed values and retry behavior before
implementation. Limit JSON request bodies to 64 KiB and serialized job
results to 1 MiB. Return an explicit size error rather than silently truncating
results.
Use stable JSON error codes with safe actionable messages for
invalid inputs, unknown IDs, unavailable or stale indexes, busy resources,
model failures, timeouts and internal failures. Distinguish an empty valid
search from failure. Do not expose absolute paths, internal tracebacks,
credentials or sensitive configuration in errors.

Use 401 for an invalid client token, 403 for an invalid session credential,
404 for an unknown or inaccessible job, 409 for conflicting idempotency key
reuse, 410 for a recognizable expired result, 422 for invalid input and 429
for capacity limits. Do not reveal whether another session's job exists. A
successful request to read a failed job returns its failed state and error in
the job response.

Require idempotency keys for answer, index-build and model-load submissions.
Scope a key to the client, session and operation. A repeated key with the same
request returns the original job; reuse with different input returns a conflict.
Check existing keys before capacity admission so a retry does not consume
another job slot. Never silently truncate source text while retaining
misleading line metadata. Compare validated requests after applying defaults
using canonical JSON, so object-key order is irrelevant while changes to
meaningful text, scope or model remain significant.

Keep at most 1,000 key records in memory for 24 hours after submission, and
never expire a record while its job is active. Reject new submissions when key
storage is full. If a job result has expired but its key remains, return an
explicit expiration error rather than starting the job again. Session
authorization still applies. After key expiry or an API restart, deduplication
is no longer guaranteed; clients must not automatically retry uncertain
submissions in those cases.

## Jobs, sessions and lifecycle

- Represent answer and other potentially long-running operations as bounded
  jobs with opaque unpredictable IDs, explicit running and terminal success,
  failure and cancellation states, and a consistent progress snapshot.
  Initially admit at most four concurrent answers, one index build and one
  model-load operation; reject excess work with an explicit busy response
  rather than queueing it. Preserve the 120-second answer heartbeat lease and
  existing answer and retrieval limits.
- Retain completed job results for at most 15 minutes, with a service-wide cap
  of 100 retained results. Reserve result capacity for admitted jobs and reject
  new result-producing jobs when it is full; do not evict results early.
  Expiry must be explicit, not an empty success.
- Apply a 120-second model-load timeout and a one-hour cooperative index-build
  deadline. A timeout does not guarantee an in-progress native operation or
  Ollama has stopped. Preserve the existing safe index-publication behavior.
- A cancellation request means **requested**, not that a synchronous filesystem,
  FAISS, embedding or Ollama operation has already stopped. Do not report a
  terminal cancelled state until the local worker has stopped; Ollama
  termination may remain unconfirmed. Keep resource slots held until workers
  actually exit.
- Support cooperative cancellation for both answers and index builds. Define
  index-build interruption separately from answer cancellation. Preserve a
  usable Streamlit Stop experience for indexing, safe publication and cleanup
  of interrupted builds; document any unavoidable change before implementation.
- Preserve session-specific selections and prevent an abandoned or cancelled
  answer from appearing in another Streamlit session. An authenticated
  session-creation request returns an unpredictable session credential once,
  bound to the client's API token; Streamlit keeps it in server-side session
  state. Require both credentials for that session's jobs. A job ID alone is
  not authorization. This prevents accidental cross-session access, not
  compromise of the Streamlit server holding the shared client token.
- Expire a session after 30 minutes without an authenticated request; polling
  counts as activity. The answer heartbeat lease is separate. Expired sessions
  cannot access results, and their active jobs receive a cooperative
  cancellation request. If Streamlit session state is lost on refresh or
  disconnect, create a new API session. Do not assume browser disconnects are
  detected immediately: abandoned answers use the 120-second heartbeat lease,
  and other inactive sessions use the 30-minute expiry.
- Keep sessions and jobs in memory. An API restart invalidates all session
  credentials and loses job and idempotency state; clients must create new
  sessions. Request cancellation on graceful shutdown, but do not claim that
  an abruptly interrupted operation or Ollama has stopped. Credential changes
  take effect after restart, so restarting temporarily interrupts all clients
  even though their other tokens remain valid.
- Bound jobs, retained results, memory, operation duration and request sizes.
  Publish explicit busy, timeout and expiration behavior rather than
  success-shaped fallbacks.

## Security and privacy

- Default Compose deployment keeps the API on a private application network
  without a host-published port; Ollama remains private. Authenticate API
  requests, including job status and cancellation. A private network is not
  authentication.
- A future or opt-in native local client may use a loopback-only host binding
  with a provisioned bearer token. No public or remote exposure is authorized
  by this proposal. Verify the actual host binding for each supported container
  engine; an internal container listener and a host-published address are
  different boundaries.
- Provision separately generated 256-bit random bearer tokens for Streamlit and
  each future desktop client. A local Python setup CLI generates, replaces or
  revokes client tokens; there is no public registration endpoint. Write each
  client token to a restricted client-specific file and atomically update
  protected API configuration containing only token verifiers. Streamlit reads
  its token from a restricted secret file; future desktop apps use the OS
  credential store. Compose uses restricted secret file mounts. Credential
  changes take effect after an explicit API restart; rotating or revoking one
  token does not invalidate other tokens.
- Do not embed credentials in source, frontend assets, URLs, examples or logs.
  Require owner-only secret files and directories on POSIX and a restrictive
  Windows ACL for the intended user or service identity. Reject symlinks.
  Verify effective Windows and Linux permissions and container access; fail
  closed if required credentials are missing or files cannot be secured. A
  client token grants its holder access to the configured scope and actions;
  it is not multi-user isolation.
- Validate allowed Host values and any present Origin against explicit
  configuration, including rejection of DNS-rebinding and unexpected browser
  origins. Specify behavior for absent Origin on non-browser clients. Do not
  enable broad CORS or rely on CORS alone for authentication. Direct browser
  API access is out of scope; if introduced later, separately design origin,
  CSRF, authentication and token handling rather than embedding a shared
  secret in JavaScript.
- Keep the API's repository mount read-only; only the backend's index and
  necessary cache locations are writable. No repository execution, arbitrary
  paths, client-controlled backend URLs, Git sync or unrestricted proxying.
  Preserve existing exclusions, safe index storage and generation handling.
- Do not log questions, source excerpts, tokens or job capabilities by
  default. Document any retained operational metadata and result lifetime.
  Authenticated clients can still copy sensitive repository content elsewhere;
  local-only binding does not protect against a compromised host or authorized
  client.

## Deployment and compatibility

- Document startup, readiness, shutdown, configuration, credential
  provisioning and recovery for the supported Compose and direct-local
  workflows. Readiness must not falsely imply that every model or index is
  ready.
- Preserve supported local and managed repository modes, existing persistent
  indexes and caches, explicit managed sync, CPU and optional GPU deployment.
  Specify container mounts, private networking, service dependencies and
  upgrade behavior before implementation. Do not automatically delete or
  migrate user data.
- For direct local use, start the API as a separate explicit process, then
  start Streamlit with its API URL and credential configured. Compose starts
  both services on its private network. If the API is unavailable or
  authentication fails, Streamlit reports an actionable error; it never falls
  back to local RAG execution. A managed convenience launcher is future work.
- Keep the existing Streamlit entry point and user-facing workflow usable.
  Document necessary configuration changes or unsupported deployments before
  release. Pin and review the selected framework and dependencies during
  implementation; do not add them merely to satisfy this document. Do not
  claim engine, platform or client compatibility without testing it.

## Documentation and UX organization

As part of implementation:

- Update the [technical documentation](../technical/README.md), including the
  RAG implementation and infrastructure guides, to describe the actual
  service boundaries, API, job lifecycle, security and deployment. Document
  the generated OpenAPI schema and how clients use it. Keep the existing MCP
  contract and independent adapter architecture accurate.
- Create `docs/ux/streamlit/` for the Streamlit-specific UX documentation and
  existing concept images. Keep `docs/ux/README.md` as the UX index, with a
  link to the Streamlit material and room for future frontend documentation.
  Preserve the descriptions distinguishing illustrative concepts from the
  implemented interface.
- Update affected relative links, documentation indexes, evaluation examples
  and reviewer references when moving UX files. Verify that linked assets
  still render and that examples and citations remain accurate. Do not create
  UX documentation for a future desktop frontend before it exists.
- Update the deployment guide, root README and other directly affected
  documentation when behavior changes. Distinguish proposals from implemented
  behavior and record any unverified configurations.

## Suggested implementation sequence

1. Define the API schema, security model, job lifecycle and deployment choices;
   review them against current Streamlit and MCP contracts.
2. Extract UI-independent services and test them against existing behavior.
   Keep MCP independent and verify its current contracts.
3. Implement the API, authentication and job lifecycle with deterministic
   service and HTTP contract tests.
4. Migrate Streamlit to the API in coherent slices, preserving session,
   progress, error and cancellation behavior.
5. Validate deployment and end-to-end behavior, update user-facing
   documentation and record limitations. A desktop frontend is a later,
   separately scoped effort.

## Acceptance and verification

- Streamlit uses only the API for backend operations and retains the
  [existing experience](../ux/README.md), including model controls, all four
  search methods, individual and all-repository behavior, indexing progress,
  citations, warnings, timing and responsive layout.
- Contract tests cover valid and invalid requests, schemas, provenance,
  error codes, size limits, idempotency and compatibility across supported API
  versions. Use deterministic fixtures and fake models and embeddings.
- Exercise missing, stale and incompatible indexes; failed and interrupted
  builds; publication and concurrent MCP reads; scope changes; session
  isolation; capacity, cancellation, timeout, restart and cleanup behavior.
- Test missing and invalid credentials, token rotation, Host and Origin
  rejection, unauthorized job access, absence of secrets in logs, read-only
  mounts and effective network bindings. Confirm no remote endpoint is exposed
  by default.
- Test the specified limits deterministically. Run a repeatable local
  benchmark for one and four concurrent answers, indexing, retained results at
  capacity and cleanup after expiry. Record latency, process memory, workload,
  hardware and model settings; compare with a recorded existing-app baseline.
  Report real-model results separately from fixture tests rather than claiming
  a universal memory or latency target.
- Run existing MCP protocol and regression tests unchanged in behavior,
  verifying that stdio tools, read-only restrictions and shared indexes still
  work without the API. Confirm no MCP operation acquires write or generation
  capabilities.
- Perform documented end-to-end checks for claimed deployment modes, including
  Streamlit desktop/mobile presentation and cancellation. Record exact
  commands, results, untested engines and real-model limitations; do not
  infer real-model quality from fixture tests.
- Verify the updated technical and UX indexes, relative links and relocated
  images, and confirm documentation matches the implemented API and UI.

## Implementation verification

The selected policies remain proposed until implementation verifies effective
file permissions and secret mounts on each supported host and container
engine, the documented API contract, and operational behavior under the
selected limits.

## Related documents

- [Project plan](plan.md)
- [UX design references](../ux/README.md)
- [Search modes](search-modes-spec.md)
- [Model selection](model-selection-spec.md)
- [MCP integration](mcp-integration-spec.md)
- [Deployment guide](../deployment.md)
