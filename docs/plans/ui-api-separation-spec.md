# UI and RAG API separation specification

**Status:** Partially implemented. A core `/v1` FastAPI and Streamlit adapter
exist, and isolated Podman image/runtime and volume-initializer checks have
passed under the earlier host-copy design. The revised in-volume Compose
credential path, including Windows Docker Desktop/Docker Engine deployment,
Docker verification and complete browser/end-to-end verification remain
incomplete. Live Podman deployment and model-answer smoke checks provide
limited evidence, but real-model answer quality and performance benchmarks
need broader verification. This status is not a claim of release
readiness.

**Created:** 2026-12-18

**Implementation:** Core implementation is present as a local FastAPI service
with in-memory sessions/jobs, a Streamlit HTTP adapter and private Compose
networking. MCP remains independent; its public tools, wire contract and
read-only behavior remain unchanged. The implementation is partial until
security, lifecycle, test, deployment and platform gaps below are resolved.

**Known implementation gaps:** The full deterministic suite currently passes,
including API-mode Streamlit tests and HTTP lifecycle tests; these do not
replace a complete browser and real-model end-to-end run. The credential
provisioner rejects symlinks and Windows reparse points; local Windows tests
exercise `icacls`, the opened credential handle's owner, DACL and resolved
path. This is not an effective-access or privileged-user audit. The repository
scanner also rejects Windows reparse points, but it does not provide
race-resistant protection against a concurrent writer. Docker validation and
Windows deployment verification are incomplete.

Podman 6.2.1 with Docker Compose provider 5.8.1 reached the Linux server and
was used for isolated synthetic builds and direct-container runtime checks.
Unique `rag-podman-fixture-*` API, app and MCP images were built successfully
and cleaned up. The API and app images now run as UID/GID 1000 and keep
repositories, index and model data off the app's direct RAG path. Direct
synthetic-container validation reached API health, API session/repository/model
operations, no-model unavailable UI states and read-only MCP protocol calls.

Current credential design (2026-12-19): the Linux `volume-init` generates a
persistent Streamlit token and API verifier in separate named volumes, not a
host bind. It validates existing pairs and fails on incomplete, inconsistent
or insecure state instead of overwriting. Independent future frontends require
their own token volumes and verifiers; Compose does not yet provision them.
See the [deployment guide](../deployment.md#compose-recovery-and-rotation-limitation)
for the explicit reset and its limitations. The revised full Compose flow on
Windows and Docker remains unverified.

On 2026-12-19, the revised initializer passed isolated Podman named-volume
checks, including restart preservation and rejection of insecure token modes.
The actual API image built and initialized fresh volumes twice; the Streamlit
image also built. These checks do not establish full Compose startup or
Windows deployment support.

Earlier fail-closed host-source boundary (2026-12-19, before in-volume generation):
- Existing and fresh data/model volumes must pass read-only inspection under
  UID/GID 1000. Incompatible entries or an inspection timeout block `volume-init`
  and therefore dependent API startup; no existing ownership/content is changed.
- Source credentials must independently be owner-only, owned by root or UID
  1000, on a native Linux permission-preserving filesystem. Translated/shared
  Windows binds cannot be certified by this Linux initializer and are rejected,
  not silently copied to private destinations.
- `tests/deployment/test_volume_runtime.py` passed against isolated Podman named
  volumes with fresh UID-1000 writes, genuinely pre-existing incompatible data/
  model entries unchanged, and exposed source-file/directory and symlink rejection.
  This test uses only a cached base image, synthetic native credentials and the
  initializer; it does not establish full API/app Compose or real-model evidence.
- Earlier Windows-host synthetic Compose success below predates source checks
  and is historical evidence only, not a supported secure credential deployment.
  Windows-host verification remains an implementation/platform gap.
- With the then-current Compose bind-mount provisioning path, Windows-host
  credentials are rejected because the Linux container cannot verify
  owner-only ACLs through the translated/shared filesystem. Do not weaken this
  check or use the earlier synthetic Compose result as current Windows
  support. A secure Windows-to-container credential provisioning path remains
  to be designed and verified.

Historical Compose runtime evidence (before source-boundary enforcement):
- A Podman-specific named-volume override preserves `index-data` and
  `embedding-models` contents and does not map or recursively change them.
- A one-shot `volume-init` service copies synthetic host credentials into
  separate read-only API/app named volumes, chowns them to UID/GID 1000 and
  sets mode `0600`; host credential files and real secrets are not copied into
  images and host files are not modified.
- A synthetic API/app Compose startup reached API health `ready`, app health,
  session HTTP `201`, repository discovery HTTP `200`, `0600` credential files
  owned by UID/GID 1000, and writes to both fresh named volumes owned by UID/GID
  1000.
- A test-only injected embedding fixture can build an in-process synthetic
  index in tests. It does not set a production environment flag, alter model
  identity or download or infer a real model.
The isolated synthetic API/app runtime used host-provisioned synthetic
credentials copied by a root one-shot `volume-init` service into separate
read-only named volumes. The API and app read mode-0600 files as UID/GID 1000;
credentials were not embedded in images or written to source control. The API
reached health HTTP 200 and API session HTTP 201. UID/GID 1000 writes succeeded
to fresh `/data` and `/models` volumes. A test-only injected embedding fixture
can build an in-process synthetic index and verify published-generation behavior
without real embeddings or model inference. Docker/real-host secret
ACL and existing-root-owned-volume migration remain unverified.

The isolated browser run used 1440×900 and 390×844 viewports. It showed the
synthetic missing-index state and no-installed-model state. It did not perform
index embedding, answer generation or real-model inference. The browser page
used its own isolated port and was left on `about:blank`; it did not interact
with or alter the existing browser page or its backend.

Historical Compose credential handling used an explicit `volume-init` copy step:
host credential files are read-only in the initializer and copied into separate
credential named volumes that are mode `0600` and owned by UID/GID 1000. The
API/app mount these volumes read-only at `/run/secrets`. This avoids embedding
real credentials in images or changing host credential files. Docker Compose
should still be tested with Docker Desktop/Docker Engine using the same initializer, and Windows ACL,
host/container UID and existing-volume migration remain unverified.

Docker Desktop/Docker Engine daemon validation was unavailable. Podman image builds and direct
synthetic-container checks ran; the Linux-native named-volume initializer test
passed, including verification that incompatible pre-existing data/model
entries and insecure source credentials fail without changing existing
contents. The historical Windows bind-mounted production credential path remained
unsupported; the new in-volume full Compose workflow has not been verified.
No isolated already-installed Ollama model was available, so real answer
quality and the one/four-answer, index, retained-result latency and memory
benchmarks remain unavailable. Desktop and mobile screenshots at 1440×900 and
390×844 show only synthetic missing-index/no-installed-model states; no answer
or citation generation was verified. AppTest and these screenshots cover
selected states, not full browser or model-backed verification. The
provisioner also supports named local client add/list/revoke operations with
independent token files and verifiers. Desktop OS credential-store integration,
independent live verifier reload and host-specific container ACL verification
remain outside the verified implementation.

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

The [Streamlit app](../../apps/streamlit/src/rag_ui/app.py) now requires the
`/v1` API and uses the
[HTTP client](../../apps/streamlit/src/rag_ui/api_client.py); it no longer has a
direct RAG fallback. The [API service](../../packages/python/src/rag_repo/api/server.py) owns
request validation and lifecycle, and
[application services](../../packages/python/src/rag_repo/api/services.py) coordinate models,
indexing, retrieval and answer work. The
[shared core](../../packages/python/src/rag_repo/core/services.py) continues to provide repository
discovery, index snapshots and retrieval. The Streamlit module still contains
presentation and session orchestration; further extraction into smaller
presentation components may be considered separately if that coupling proves
difficult to maintain.

The separate [MCP adapter](../../packages/python/src/rag_repo/mcp/server.py) already uses the
shared core. It exposes read-only stdio discovery and search, not index builds
or answer generation. **Keep MCP unchanged:** do not change its tools, wire
contract, transport, permissions, deployment or require it to call the new
HTTP API. Existing shared core contracts and published indexes must remain
compatible. Any shared-core refactoring must preserve MCP behavior.

### Repository layout

Keep the UI, backend Python distribution and slide presentation in distinct
top-level application/package directories:

```text
apps/
  streamlit/
    src/rag_ui/
      app.py
      api_client.py
      mermaid.py
      mermaid/             # generated, pinned Mermaid browser assets
  presentation/            # Reveal.js source, build scripts and tests
packages/
  python/
    src/rag_repo/
      api/                 # API, lifecycle, services, answer worker, transport
      core/                # shared indexing, retrieval and repository logic
      mcp/                 # independent read-only MCP adapter
tests/
  apps/streamlit/          # Streamlit, API client and Mermaid tests
  python/
    api/                   # API and answer-worker/transport tests
    core/
    mcp/
  deployment/              # deployment tests remain here
deploy/docker/             # Compose files and service-specific container assets
```

The UI must continue to call the authenticated API client; do not duplicate
token handling or add a direct RAG fallback. Keep API and MCP contracts,
storage behavior and security boundaries unchanged. Update package/import
references, test and build configuration, CI, deployment entrypoints and
documentation to match these paths. Docker contexts and generated Mermaid
assets must remain explicit and reproducible, and presentation build assets
must remain local to `apps/presentation/`. Do not add empty placeholder
projects.

## Proposed architecture and scope

The implemented code architecture is shown in the
[current Streamlit/API/core/MCP diagram](../diagrams/architecture/rag-flow.svg). The
following image remains a proposal; its future desktop client is not
implemented.

![Illustration of the proposed UI, local API and storage layers, with the
existing MCP adapter connecting independently to the shared RAG core.](../diagrams/proposals/ui-api-separation-proposed.png)

The illustration is a visual overview. The diagram and requirements below
define the proposed boundaries; native desktop access is future or opt-in.

```mermaid
flowchart LR
    Browser["Browser"]
    UI["Streamlit frontend"]
    Desktop["Future desktop frontend<br/>not in this scope"]
    API["Local HTTP API"]
    Services["UI-independent application services<br/>jobs, indexing, models, answers"]
    Core["Shared rag_repo.core"]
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
  API, not a side effect of a status request. All starts no automatic builds;
  Streamlit can explicitly build or refresh an individual repository from All.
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
| Read global index-build activity without rescanning repositories | `GET /v1/index-build-status` |
| Read current published generations without loading indexes | `GET /v1/index-snapshot-status` |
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

The instructions below are historical. The Streamlit UX guide has since moved
to [frontend UX](../ux/frontends/streamlit/README.md), shared concepts remain
separate, and a proposed desktop UX is now documented.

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
