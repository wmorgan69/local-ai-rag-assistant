# MCP Streamable HTTP transport specification

**Status:** Proposed; not implemented or verified. The current MCP integration
uses client-launched stdio. This document does not authorize exposing an HTTP
endpoint or imply that an HTTP deployment is available.

**First recorded in Git:** 2026-12-15

**Implementation:** Not implemented.

## Goal and scope

Explain and design an optional, independently running MCP service for clients
that connect over HTTP. The initial proposed deployment is **local-only** and
opt-in. Stdio remains the default; Streamlit and existing stdio clients must
continue to work unchanged.

The HTTP adapter would reuse the read-only tools, shared core, provenance,
freshness checks and error contracts in the
[MCP integration specification](mcp-integration-spec.md). It would not build
indexes, sync repositories, download models, generate answers, execute code or
write repository files in response to requests. Remote access, multi-user
hosting and write-capable tools require separate designs and are not authorized
by this proposal.

## Proposed architecture

```mermaid
flowchart LR
    Client["Local MCP client"]
    Browser["Browser or untrusted local process"]
    Gateway["HTTP boundary<br/>authentication, Host and Origin checks"]
    MCP["MCP HTTP adapter<br/>read-only tools"]
    Core["Shared rag_repo.core<br/>freshness and retrieval"]
    Index["Published index generations<br/>read-only"]
    Repo["Configured repositories<br/>read-only"]
    App["Streamlit app<br/>builds and refreshes indexes"]

    Client -->|"Authenticated MCP requests"| Gateway
    Browser -.->|"Rejected unless explicitly authorized"| Gateway
    Gateway --> MCP
    MCP --> Core
    Core --> Index
    Core --> Repo
    App -->|"Publishes generations"| Index
```

The diagram describes trust boundaries, not a particular proxy or new port.
Authentication and validation must protect every MCP connection; loopback
binding alone does not establish client identity.

## Protocol and lifecycle

- Use the MCP SDK's **Streamable HTTP** transport, not the superseded
  HTTP+SSE transport. Implement the negotiated protocol version, initialization,
  request and notification handling, HTTP status codes, and session behavior
  required by the supported SDK and protocol version.
- An independently running process serves the MCP endpoint. Clients use HTTP
  POST for messages; GET streaming is optional and may return 405 when not
  supported. Do not promise server-initiated notifications, streaming or
  resumability unless implemented and tested.
- Choose and document stateless or stateful operation before implementation.
  If sessions are used, protect unpredictable session identifiers, bind them
  to the authenticated principal, expire them, and handle termination and
  protocol-version negotiation correctly. A session ID is not authentication.
- Handle explicit MCP cancellation, request timeouts, disconnects and
  shutdown. A disconnect is not itself proof of cancellation; synchronous
  filesystem, embedding and FAISS calls may not stop immediately.

```mermaid
sequenceDiagram
    actor User
    participant Client as MCP client
    participant Boundary as HTTP security boundary
    participant Server as MCP adapter
    participant Core as Shared retrieval core
    User->>Client: Request repository evidence
    Client->>Boundary: Initialize over HTTP
    Boundary->>Boundary: Validate Host, Origin and credentials
    alt Validation fails
        Boundary-->>Client: Reject request
    else Validation succeeds
        Boundary->>Server: Initialize
        Server-->>Client: Negotiated MCP response
        Client->>Boundary: Authenticated search request
        Boundary->>Server: Validated request
        Server->>Core: Check scope and index, retrieve
        Core-->>Server: Evidence or explicit failure
        Server-->>Client: MCP result or error
    end
```

## Security and privacy requirements

- Require authentication for all endpoint methods, including initialization,
  streaming and session termination. Select a client-compatible mechanism,
  credential provisioning, rotation and revocation before implementation;
  never put credentials in source, URLs, logs or examples. Client approval and
  possession of a session ID do not replace authentication.
- Authorize every discovery and search request. The first local design may
  grant one authenticated principal access to the configured scope; it must
  not claim per-repository isolation unless that policy is implemented and
  tested. Preserve the existing all-repositories fail-closed behavior within
  the authorized scope.
- Validate the request `Host` against explicitly configured hosts and validate
  every present `Origin` against a narrow allowlist. Reject invalid origins;
  define the handling of absent Origin headers for non-browser clients. Do not
  allow arbitrary origins or rely on CORS alone for authentication. Test DNS
  rebinding and browser-origin attacks.
- Default to loopback-only host exposure, with no public port. For containers,
  distinguish the container listener from the host-published address and
  verify the effective binding on each supported engine. Do not trust
  forwarded headers from arbitrary clients. TLS, trusted proxy boundaries,
  credential transport and remote authorization need a separate design before
  non-loopback access is considered.
- Keep repository and index mounts read-only for the MCP service. Restrict it
  to configured repositories and published index generations; no client-supplied
  filesystem paths. Preserve scanner exclusions, immutable snapshot handling
  and offline embedding behavior.
- Bound concurrent operations, queued requests, request and response sizes,
  session lifetime and rate; define rejection and timeout behavior. Specify
  limits for the whole service, not just each client, and retain explicit
  errors rather than partial results or fallback retrieval modes.
- Treat retrieved content as untrusted and potentially sensitive. Do not log
  queries, excerpts, credentials or session IDs by default; document remaining
  operational metadata. A local endpoint cannot prevent a client from sending
  evidence to a cloud model or retaining it in chat history.

## Configuration and deployment

Design configuration only after selecting the authentication mechanism and
client compatibility. Provide a disabled-by-default service, a documented
loopback address and port, secure credential provisioning and clear startup,
readiness, shutdown and troubleshooting instructions. Do not publish a
working command or claim Docker, Podman, VS Code or other client compatibility
until tested. Preserve the stdio Compose profile and current mounts.

Indexes are managed by the existing application workflow. HTTP requests never
trigger a rebuild. Define how concurrent refreshes and retained immutable
generations are managed, including disk usage and any future cleanup, before
changing the existing snapshot lifecycle.

## Verification and acceptance

- Exercise initialization and actual tool calls with the supported protocol
  version and a real MCP client; perform a separate VS Code smoke test. Verify
  returned excerpts, repository IDs and line ranges against a synthetic
  repository.
- Verify authentication failures, authorization boundaries, revoked credentials,
  invalid and missing Host/Origin cases, DNS rebinding attempts, and that
  browser requests cannot bypass protection. Verify TLS and proxy behavior
  before any future remote deployment.
- Test missing, stale and incompatible indexes; all-scope failure; read-only
  mounts; offline embeddings; concurrent refreshes; resource limits;
  cancellation; session expiration; disconnects and graceful shutdown.
- Confirm loopback-only effective host binding in each claimed deployment,
  check no sensitive values appear in logs, and verify stdio and Streamlit
  behavior remain unchanged. Record exact commands, results and limitations.

## Open decisions

- Which authentication scheme can supported local MCP clients use securely,
  and how are credentials provisioned and rotated?
- Is a single local principal sufficient, or does a future use case require
  separately authorized repository scopes?
- Is stateless HTTP sufficient, and are streaming or resumable sessions needed?
- Which service-wide limits and container engines can be supported and tested?
- What separate threat model and deployment would be needed for remote access?

## References

- [MCP Streamable HTTP transport](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- [MCP integration and verification status](mcp-integration-spec.md)
- [Deployment guide](../deployment.md)
