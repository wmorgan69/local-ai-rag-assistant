# Local HTTP API

The implemented FastAPI service in
[`rag_repo.api.server`](../../packages/python/src/rag_repo/api/server.py)
provides the repository, index, model and answer operations used by the
Streamlit adapter. It is an application-local API, not a public or
multi-tenant service.

![Current implementation architecture: Streamlit calls the authenticated API; the API uses shared core and Ollama; independent MCP uses shared core.](../diagrams/rag-flow.svg)

This is the actual code architecture. The separate
[UI/API separation proposal](../plans/ui-api-separation-spec.md) and its PNG
are proposals and historical design material; they are not evidence that
future desktop clients exist. The diagram does not claim that Docker Compose,
Windows credential provisioning or real-model answers have been verified.

## Contract source

The contract is defined in `server.py` by the Pydantic request models and
route handlers. FastAPI generates OpenAPI from those definitions; the
application exposes it at `/v1/openapi.json` (and FastAPI's default
`/openapi.json`). The health endpoint is deliberately excluded from the
generated schema. The deterministic contract tests are in
[`tests/python/api/test_api_contract.py`](../../tests/python/api/test_api_contract.py).

## Authentication and request policy

`POST /v1/sessions` requires a configured client token, supplied as
`Authorization: Bearer <token>`; the implementation also accepts
`X-API-Token`. It returns a `session_id`, a random `session_credential`, and
`expires_in_seconds`. Session-bound operations require both the client token
and these session headers:

```http
X-Session-ID: <session_id>
X-Session-Credential: <session_credential>
```

The client token and session credential are both required for session-bound
operations. Sessions are held in memory and expire after 30 minutes without
activity. Jobs are owned by the creating session and are not discoverable from
another session.

Provisioned tokens are generated from 256 random bits. If configuring
`RAG_API_CLIENT_TOKENS` directly, use independently generated tokens of
equivalent entropy, not passwords or human-chosen strings; the direct setting
requires the URL-safe format produced by `secrets.token_urlsafe(32)` but cannot
verify randomness. Existing direct tokens in other formats must be replaced.
Verifiers use PBKDF2-HMAC-SHA256 with a separate random salt per token.
Legacy SHA-256 verifier files are rejected and must be re-provisioned; see
the [deployment guide](../deployment.md#api-credential-provisioning).
Successful authentications are cached in memory using a process-local keyed
identifier. Verification concurrency is bounded; a busy verifier returns 429.

The API rejects unapproved `Host` values and, when an `Origin` header is
present, origins not listed in `RAG_API_ALLOWED_ORIGINS`. These checks do not
replace authentication or transport protection. JSON request bodies are
strictly parsed, must be objects and are limited to 64 KiB; chunked JSON
requests are rejected. The answer and model-load request schemas reject
unknown fields. The question is 1–2,000 characters, repository scope 1–2,048
characters, and model name 1–512 characters. Job results and serialized job
responses are bounded to 1 MiB.

In the default Compose definition, the API has no published host port and the
Streamlit server calls it over Compose networking. Do not expose it on an
untrusted network. Compose uses HTTP on its local service network; this is not
a general remote-client security design.

## Endpoints

All application endpoints are under `/v1`. Health, session creation and the
generated OpenAPI routes do not require session authentication. The configured
host/origin policy still applies.

| Method and path | Request | Result |
|---|---|---|
| `POST /sessions` | Client token only | `201`; creates an in-memory session |
| `GET /repositories` | — | Configured repository identities, labels, availability and index state; also reports whether an index build is active |
| `GET /index-build-status` | — | Global `index_build_active` flag; does not rescan indexes |
| `GET /index-snapshot-status` | — | `repository_generations` map of opaque repository IDs to generation IDs or `null` |
| `GET /models` | — | Configured and installed model names, Ollama status and allocation observations |
| `POST /model-checks` | — | Rechecks the model status by querying Ollama |
| `POST /model-load-jobs` | `{"model":"..."}` | Starts a model-load job for a configured, installed model |
| `POST /repositories/{repository_id}/index-jobs` | — | Starts an index-build job for a configured repository |
| `POST /answer-jobs` | `{"question":"…","repository_scope":"…","model":"…","method":"Semantic"}` | Starts an answer job; method is `Semantic`, `Keyword`, `Hybrid` or `Iterative`; scope is an opaque repository ID or `all` (the latter requires multiple configured repositories) |
| `POST /mermaid-renders` | `{"source":"flowchart LR\n A --> B"}` | Returns a bounded `image/png`, or `503 renderer_unavailable` when the renderer cannot be reached |
| `GET /jobs/{job_id}` | — | Returns this session's job state, progress, result/error and expiry information |
| `POST /jobs/{job_id}/cancel` | — | Requests cancellation of this session's job |
| `GET /health` | No authentication | Reports API credential-configuration readiness only; models and indexes are marked `not_checked` |
| `GET /openapi.json`, `GET /v1/openapi.json` | No authentication | FastAPI-generated OpenAPI document |

Mermaid rendering requires the client token and session headers. Source is
limited to 4,096 UTF-8 bytes and the PNG to 4 MiB and 2,048 pixels in either
dimension. Default Compose includes the isolated renderer. The
endpoint returns `503` if it is unavailable after API startup; clients should
retain the source when a preview fails. See the
[deployment guide](../deployment.md#mermaid-renderer) for startup requirements.

New asynchronous submissions return `202` with a job representation; a
replayed idempotent submission returns `200`. The job object contains `id`,
`operation`, `state` and `progress`, plus `result` or `error` when available.
`state` can report `running`, `cancelling`, `success`, `failure` or
`cancelled`. Service failures after admission are often represented as a
failed job rather than an HTTP error from the job-creation request.

All three job-creation endpoints require an `Idempotency-Key` header of at
most 256 characters. Reusing the key for the same client, session, operation
and canonical request returns the original job. Reusing it with different
input returns `409 idempotency_conflict`.

Errors use an object shaped like
`{"error":{"code":"...","message":"..."}}`. Validation and capacity errors
are explicit; common statuses include `401`, `403`, `404`, `409`, `410`,
`413`, `422`, `429` and `503`. A repository-configuration failure returns
`503 repository_unavailable`. Unexpected job failures use a generic
client-facing message; API service logs may contain diagnostic details and
should be protected accordingly.

## Session, job and retention lifecycle

Lifecycle state is process-local:

- Up to 128 active sessions are admitted. A session expires after 30 minutes
  idle; expiration requests cancellation of its running jobs.
- At most four answer jobs, one index build and one model-load operation can
  run concurrently per API process.
- Up to 100 completed-job results are retained. Results expire 15 minutes
  after completion; an expired job returns `410 result_expired`.
- Up to 1,000 idempotency records are kept for up to 24 hours, subject to
  expiration and capacity limits.
- Answer jobs require a browser/client heartbeat at least every 120 seconds.
  The Streamlit adapter heartbeats while polling. An abandoned or suspended
  client can cause cancellation.
- Index builds have a one-hour deadline; model-load operations have a
  120-second deadline. Ollama generation transport has bounded responses and
  a five-minute total limit for ordinary model calls, with separate iterative
  limits.

Cancellation is cooperative. The API asks the worker or transport to stop,
but cannot confirm that Ollama inference has stopped. Synchronous filesystem,
FAISS, embedding or other native work may need to finish before its worker
unwinds.

Because sessions, jobs, locks and idempotency records are in memory, they are
not durable across process restarts and are not coordinated across multiple
API worker processes or replicas. The current deployment model is one API
process. Index generations persist separately; a persisted index does not
make API job state durable.

## Service and trust boundaries

- Repository paths are selected from server configuration. Requests use
  opaque repository IDs; clients cannot provide filesystem paths.
- The API reads configured repository data, builds/publishes indexes and
  coordinates embeddings, retrieval and Ollama calls. It is not a general
  Ollama or filesystem proxy.
- The independent MCP adapter uses `rag_repo.core` for read-only discovery
  and retrieval. It does not call the HTTP API, build indexes or generate
  answers.
- Repository content and model responses are untrusted. Citation and
  quotation checks do not verify factual support or prevent prompt injection.
  See [shared core architecture](repo_rag.md) and the
  [MCP adapter guide](repo_mcp.md).
- The browser does not call this API directly; Streamlit is the authenticated
  server-to-server client. See the [Streamlit adapter guide](frontends/streamlit.md).

## Verification status and limitations

The API contract and lifecycle are covered by deterministic HTTP tests, but
tests do not establish deployment support or real-model answer quality. The
[separation plan](../plans/ui-api-separation-spec.md) records that Docker
Desktop/Docker Engine runtime validation remains unavailable on this host. Compose now generates
credentials inside Linux named volumes rather than binding host credentials.
An isolated CPU model check later returned one supported but uncited answer
through the API; it is not a quality or performance benchmark, and did not
test the complete Streamlit or desktop answer path. See the
[deployment evidence](../deployment.md#optional-avalonia-desktop). Do not
infer broader capabilities from the API schema, unit tests, synthetic
fixtures or architecture diagram.

For declared services and volume behavior, see
[Docker infrastructure](docker-infrastructure.md) and the
[deployment guide](../deployment.md).
