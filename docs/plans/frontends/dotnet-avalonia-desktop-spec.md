# .NET Avalonia desktop frontend specification

**Status:** Proposed; not implemented or validated.

**Created:** 2026-12-20

**Implementation:** This document and the accompanying
[.NET Avalonia UX specification](../../ux/frontends/dotnet-avalonia/README.md) describe future work.
They do not add an app, a Docker image, or a runnable deployment.

## Goal and scope

Build a C#/.NET Avalonia desktop application with the same user-facing
functionality as the current [Streamlit app](../../../apps/streamlit/). Run its
Linux build in Docker and present its native desktop in a browser using
VNC/noVNC. The browser is a remote display and input client, not the
application UI or an API client.

The existing Python HTTP API remains the sole owner of repository discovery,
scanning, indexing, retrieval, model operations and answers. The Avalonia
application is an additional client, not a RAG rewrite. Streamlit and its
existing deployment must continue to work. Match behavior and safety, not
framework-specific widget appearance or pixel-perfect mockups.

The [Streamlit behavior baseline](streamlit-behavior-baseline.md),
[current API contract](../../technical/api.md), and current code define parity;
proposals in older plans are not proof of implemented behavior.
Native Windows distribution, a .NET RAG engine, multi-user hosting and public
internet access are outside the initial scope.

## Proposed architecture and placement

```mermaid
flowchart LR
  Browser["Local browser<br/>noVNC"] -->|"loopback HTTP and WebSocket"| Gateway["Desktop ingress<br/>Host and Origin checks"]
  Gateway -->|"private WebSocket"| VNC["noVNC / websockify<br/>and VNC server"]
  VNC --> Display["Linux virtual display"]
  Display --> UI["Avalonia .NET app<br/>MVVM"]
  UI -->|"private authenticated HTTP"| API["Existing Python API<br/>single process"]
  API --> Repo["Configured repositories<br/>read-only"]
  API --> Index[("Persistent indexes<br/>and embedding cache")]
  API --> Ollama["Private Ollama service"]
```

- Place the future solution, project, views, view models, API client and
  UI-specific resources under `apps/dotnet-avalonia/`. Put focused tests under
  `tests/apps/dotnet-avalonia/`, following the resulting .NET test conventions.
- Put the proposed image, startup/supervision configuration and an opt-in
  Compose override or profile under `deploy/docker/`. Keep default Streamlit
  Compose and existing repository, Git-sync, model and GPU options working.
  Add a distinct loopback port for the desktop so both frontends can coexist.
- Use MVVM: views bind to presentation state and commands; view models
  orchestrate workflows through a typed API client. Neither views nor the
  client read repository files, FAISS data or model volumes, invoke indexed
  code, or talk directly to Ollama.
- Build for Linux with a supported, pinned .NET SDK/runtime, Avalonia and
  compatible Linux GUI libraries. Select exact versions, supported
  architectures and base-image digests during implementation, record their
  support and licenses, and test the resulting combination. A self-contained
  publish is an alternative to shipping a separate runtime.
- The runtime needs a virtual display, an Avalonia process, a VNC server and
  noVNC/websockify. A small supervisor must start them in dependency order,
  surface startup failures and exit or mark the service unhealthy if a
  required component dies. Shut down child processes cleanly. The exact
  packages and compatibility are implementation decisions, not verified here.

## Proposed libraries and runtime components

These are starting choices, not installed or validated dependencies. Select
compatible supported versions, pin external packages and images, and review
their licenses and security before implementation.

| Component | Proposed use |
|---|---|
| Avalonia UI | Native cross-platform desktop controls and views, built for Linux in the container. |
| CommunityToolkit.Mvvm | View-model properties, commands and change notification. |
| `System.Net.Http` and `System.Text.Json` | Built-in .NET HTTP communication and JSON handling for the existing API. |
| xUnit | Focused .NET tests; use a mock HTTP handler for deterministic API-client tests. |
| Xvfb | Virtual Linux display for the native application. |
| VNC server | Connect the virtual display to a remote desktop session; select and validate an implementation. |
| noVNC and websockify | Browser-based VNC client and WebSocket-to-VNC bridge. |

Xvfb, the VNC server, noVNC and websockify are container runtime components,
not .NET libraries. The Mermaid preview renderer remains to be selected and
must meet the isolation and network restrictions described below.

## Functional parity

Implement the workflows and safeguards in the
[Streamlit behavior baseline](streamlit-behavior-baseline.md), using the
[.NET Avalonia UX specification](../../ux/frontends/dotnet-avalonia/README.md) for
desktop-specific presentation. Preserve the existing embedding model when
changing answer models.

Mermaid previews must provide isolation and network restrictions at least
equivalent to the current renderer. If that cannot be demonstrated, treat
parity as incomplete, show the original source and an explicit
preview-unavailable message rather than weakening the boundary.

## API and job lifecycle

- Implement the existing `/v1` contract rather than inventing a second RAG
  protocol. Authenticate with a dedicated bearer credential, create an API
  session, and send both session headers on session-bound operations. Keep
  credentials out of UI assets, logs, URLs and version control.
- Provision an **independent** Avalonia token and API verifier in separate
  restricted named volumes; mount only the token read-only into the desktop
  service and only verifiers into the API. Extend the existing initializer
  non-destructively: preserve and validate the Streamlit pair, fail closed on
  incomplete, mismatched or insecure state, and document explicit recovery.
  Current Compose provisions only Streamlit; named-client support in the host
  provisioner does not by itself implement this Compose flow. Credential
  changes and API restart must be handled without silently losing existing
  verifiers or index/model data.
- Submit index, model-load and answer jobs with a unique idempotency key per
  logical operation; retain the key for retries of that same request. Poll
  state/progress, including answer heartbeats within the API's 120-second
  limit, even when the browser is disconnected while the desktop remains
  active. A disconnected browser is not a separate API session.
- Handle session expiry, API restart, expired results, contention and
  cancellation explicitly. Re-establish a session when appropriate, but do
  not claim to recover jobs owned by a lost session or replay an uncertain
  submission as a new operation. Show errors rather than falling back to
  another scope, model or direct backend. Poll global index activity and
  generation snapshots so changes by another client are visible.
- Use bounded timeouts and responses, strict JSON handling, and no ambient
  proxy inheritance for the local API connection, matching the existing
  client's security properties. Marshal updates to the UI thread; operations
  must not freeze the window. Keep UI selections and displayed results in
  the desktop process for the session, not in an invented persistent history.

## Container and remote-desktop boundary

- Default to a loopback-only browser endpoint, for example a separately
  configured host port, without publishing the API, raw VNC or virtual
  display. Keep the desktop on the private UI network and Ollama on its
  existing backend network. Expose only the noVNC HTTP/WebSocket gateway.
- Restrict accepted HTTP Host and WebSocket Origin values to the intended
  local origins; reject untrusted origins, missing or malformed Origin on
  browser WebSocket upgrades, and rebinding attempts. Test both HTTP and
  WebSocket paths. The current Streamlit gateway's Host check alone is not
  sufficient for noVNC; do not assume Streamlit's Origin protection applies.
  Loopback and these checks are not user authentication or protection against
  other local processes. Do not advertise remote/public access.
- Use one shared desktop and one API session per running desktop instance:
  multiple browser connections can see and control the same session, not
  isolated user sessions. Document this and disconnect/reconnect behavior.
  A browser disconnect must not imply that the desktop or a job has stopped.
  Multi-user isolation, authentication and encrypted remote transport require
  a separate design.
- Run components as non-root where feasible, with a read-only root filesystem,
  dropped capabilities, no-new-privileges and narrowly scoped temporary
  writable storage. Do not mount repository, index, model or API-verifier
  volumes into the desktop container. Pin and review dependencies and images;
  document any required exception and its justification.
- Display source text and model output as untrusted. Disable active HTML,
  links, images and automatic network access in answer rendering; render
  source excerpts as text. Isolate Mermaid rendering, block diagram-initiated
  network access and test malicious inputs. Do not expose secrets through
  screenshots, clipboard integration, logs or diagnostic bundles.

## Delivery and acceptance

1. **Foundation:** scaffold `apps/dotnet-avalonia/`, typed API adapter, MVVM shell
   and deterministic fake-API tests. Verify independent credentials and
   unchanged Streamlit startup before connecting real services.
2. **Parity:** implement every workflow and state above; cover session and job
   lifecycle, cross-client freshness, rendering and error handling. Compare
   observable behavior against the current Streamlit tests and UX guide.
3. **Container:** add the opt-in image and Compose integration; validate
   startup, private networking, loopback exposure, supervision, reconnect,
   shutdown and credential persistence/failure cases without touching existing
   user volumes. Document setup, model prerequisites, port, resource needs,
   troubleshooting and explicit cleanup in the deployment guides.
4. **End-to-end:** with isolated fixtures and synthetic credentials, exercise
   repository selection, indexing, model readiness, question, answer,
   citations, Mermaid preview, refresh and cancellation through noVNC. Test
   desktop and narrow browser viewports and keyboard access. Separately record
   real-model results and hardware/platform details; a mock API, a successful
   container build or a visible window is not proof of model quality or parity.

Required checks include .NET build and tests; API contract and existing
Streamlit regression tests; rendering/security tests with untrusted excerpts;
HTTP Host and WebSocket Origin rejection; tests for credentials and retained
volumes; and a browser-driven noVNC smoke test. Verify Docker on a supported
Linux-container host and explicitly record each tested host/engine; do not
claim Windows, macOS, Podman, GPU or mobile support without testing it.
Record exact commands and results, independent code/security/UX reviews,
desktop/narrow evidence, unverified states and residual risks in the handoff.
