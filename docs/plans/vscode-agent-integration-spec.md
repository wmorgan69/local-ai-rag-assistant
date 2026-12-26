# VS Code agent client specification

**Status:** Proposed; no VS Code client, API host exposure or workspace mapping
described here is implemented or verified by this specification.

**Recorded:** 2026-12-24

## Goal and dependencies

Provide an opt-in VS Code experience for submitting questions to this
application's agent harness and displaying its activity, answer and evidence.
Streamlit, Avalonia and VS Code remain clients of the same server-side
behavior; the harness must not import or depend on any frontend.

This spec depends on the implemented
[unified Agent context/result contracts](agent-harness-spec.md#shared-context-results-and-progress).
The [v2 UX concepts](../ux/README.md#v2--proposed-context-and-repository-modes)
are product-level references, not a requirement to reproduce Streamlit layout
inside VS Code. A future client must detect server capabilities and offer
only combinations actually supported. The server supports one Agent with
`none`, `repository` and `all` context; file context is future work.

## Existing integration boundaries

These are separate workflows:

1. The existing [read-only MCP adapter](../technical/repo_mcp.md) lets an MCP
   client search indexed excerpts. The client owns its agent and model; MCP
   does not run our answer harness or call Ollama.
2. The opt-in [VS Code Ollama integration](vscode-ollama-integration-spec.md)
   lets a supported editor client select a local model. It does not by itself
   provide repository retrieval or run our harness.
3. This proposed client submits an answer job to the application API, which
   runs our harness and selected model. It does not require the MCP adapter or
   VS Code's model provider.

No automatic routing, fallback or sharing of one workflow's data with another
is implied. Selecting a local model in one workflow does not establish that
other editor providers, extensions or telemetry are local-only. MCP clients
may send excerpts to their selected provider.

## Experience

Provide a dedicated client surface, using an appropriate supported VS Code
extension API chosen during implementation. Do not assume a specific chat
participant API or editor version until verified. Show controls in this order:
**Search & answer mode**, **Context / repository**, **Answer model**, then
**Index**. Use the same context semantics and captured attribution as the
shared contract; Agent with no repository requires no index, while a
repository scope requires an available, current index.

```text
Search & answer mode: [ Agent               ]
Context:              [ my-project         ]
Answer model:         [ local-model        ]
Index:                  Ready

Question: [ Explain how authentication works.          ]
          [ Ask ]  [ Stop ]

Activity: Search → Inspect → Show Mermaid → Finish
Answer:   The middleware checks requests. [1]
Sources:  [1] my-project · auth.py · lines 24–52
          [ View indexed excerpt ]  [ Open in editor ]
```

The question, answer and source above are fictional. Show running progress and
validated display content as partial until completion. Retain the captured
question, mode, model and scope with the answer if controls change; preserve
the draft and the previous answer if a later request fails or is cancelled.
Show insufficient evidence, missing/stale indexes, unavailable models, API
errors, limits and cancellation explicitly. **Stop** requests cooperative
cancellation; do not claim that Ollama has stopped inference.

Display source excerpts and generated text as untrusted. A citation identifies
the indexed evidence but does not verify its support. Generated code is text,
not executed or saved; generated Mermaid is unverified and its source remains
available if preview is unavailable. Rendering must not execute HTML, scripts,
commands or repository content, load remote resources, or expose untrusted
command links. An isolated preview may be used only after its security and
platform compatibility are verified.

## Client, API and context

- Use the existing authenticated, session-owned answer-job API through a
  client adapter; do not embed a second harness, load indexes in the extension,
  or pass frontend objects to the core. Translate request and result data
  through the [shared contracts](agent-harness-spec.md#shared-context-results-and-progress).
  The
  [current API reference](../technical/api.md) remains authoritative.
- Retrieve configured repository IDs, model availability and index state from
  the server. Submit explicit scope and model identifiers; do not send local
  paths or client-supplied index generations as authority. Preserve the
  server's captured generation and returned attribution.
- Create a session and use its credentials for its jobs. Preserve idempotency
  keys, polling and heartbeat requirements, session ownership, job expiry and
  the server's bounded cancellation and error semantics. Do not replay a
  possibly completed request as a new job after a disconnect without an
  explicit user decision.
- Render ordered event snapshots without duplicates using job-local sequence
  numbers. Respect a completeness indicator when supported; today's API may
  reduce progress, and failed/cancelled jobs may lack a stop reason. Use job
  state and error as authoritative, and never present a partial trace as
  complete or successful.
- Keep server-owned model/tool budgets and deadlines authoritative across the
  whole run. The client cannot grant tools, widen scope or choose an
  unconfigured model. Do not store prompts, source excerpts, activity or
  credentials in extension logs, telemetry or persistent history by default.

### Connection and trust

The current API is private to the application network by default; the
existing Ollama loopback override is **not** an API endpoint. Design and
verify an explicit, opt-in connection mechanism before a host VS Code client
can reach the API. Preserve the existing client-token, session, host and
origin checks and session isolation. Prefer a local, least-privilege
connection; a loopback listener is still reachable by other local processes
and is not authentication. Any authenticated gateway, port publishing,
credential provisioning or transport protection is a separate implementation
decision and must not expose the service to an untrusted network by default.
Do not weaken the API's existing trust boundary to make the client work.

Store client secrets using an appropriate VS Code secret-storage mechanism,
not workspace files, settings, prompts or logs. Require explicit user setup
and approval before changing extension settings, installing components,
publishing ports, recreating services or accessing repository data. Respect
VS Code workspace trust and avoid automatic activation that reads or submits
untrusted workspace content.

Initially target explicitly configured local VS Code sessions. WSL, Dev
Containers, SSH and other remote environments have different filesystem and
loopback boundaries and remain unsupported until separately designed and
verified. Never assume that the editor host and the container share paths.

### Mapping source locations

Server repository IDs are opaque and do not imply a local workspace path.
Offer an explicit, user-confirmed mapping between a returned repository ID
and a trusted local workspace folder; do not guess from a matching folder
name or automatically map all roots. Reject ambiguous mappings and allow
unmapping. If multi-root support is added later, it requires an explicit
mapping per repository.

Always allow the bounded indexed excerpt to be viewed without a mapping.
Offer **Open in editor** only when the mapped workspace and repository-relative
path can be validated to remain inside the selected root, without traversal,
absolute paths or symlink escapes. Treat source paths and labels as untrusted,
not commands or URIs. If validation or mapping is unavailable, keep the
excerpt and location visible but disable opening rather than guessing.

Opening a current workspace file does not prove it matches the indexed
generation. Compare safely when possible and warn or disable line navigation
if the file or index has changed, is unavailable or cannot be verified; do not
silently present current file lines as the retrieved snapshot. Opening a file
never edits it or executes its content.

## Delivery and acceptance

1. Implement and verify the shared harness contracts and compatible API
   exposure first; preserve existing clients and General's no-repository
   default. Document the wire version and capability discovery.
2. Design and review the opt-in local connection and secret provisioning;
   verify deployment and rollback without changing unrelated services,
   repositories, indexes or model volumes.
3. Implement a thin VS Code client for supported server capabilities. Start
   with one explicit repository mapping; add remote or multi-root support only
   after their boundaries are verified.
4. With a deterministic fake server, test no-repository and scoped requests,
   attribution after control changes, progress deduplication and reduction,
   limits, idempotency, heartbeat, timeout, cancellation, expiry, partial
   output, malformed responses, incompatible contracts and session isolation.
5. Test untrusted HTML, Markdown, commands, diagrams and source paths;
   traversal, symlink escapes, unmapped/mismatched workspaces and changed
   files must not execute content or open an unintended target. Test keyboard
   access, screen-reader labels and narrow editor layouts.
6. Verify the supported local VS Code, extension host and runtime combination
   against a real local model and indexed synthetic repository, including
   citations, activity, Stop and failure paths. Report exact versions and
   limitations; fake-server tests do not establish model quality or privacy
   of unrelated editor features.

Update the API, deployment and user documentation only for behavior that is
actually implemented and verified. Do not publish indexed content, credentials
or model caches as test artifacts.

## Out of scope

Editing repository files, terminal or command execution, automatic model
downloads, cloud fallback, automatic workspace uploads, MCP server changes,
remote VS Code support and a claim that the entire editor operates offline.
