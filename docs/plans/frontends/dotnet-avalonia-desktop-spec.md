# .NET Avalonia desktop frontend specification

**Status:** Implemented and deployed locally with Podman for showcase use;
visual review is complete for the user-reviewed scope. Accessibility and other
acceptance limitations remain below. Production readiness is not established.

**Created:** 2026-12-20

**Implementation:** The application and image definitions are under
`apps/dotnet-avalonia/` and `deploy/docker/`. Local Podman deployment and
user-reviewed visuals are confirmed; comprehensive end-to-end behavior and
other acceptance criteria remain unverified. This specification and the
accompanying [.NET Avalonia UX specification](../../ux/frontends/dotnet-avalonia/README.md)
also describe remaining work.

The optional `deploy/docker/compose.avalonia.yaml` overlay defines the
desktop and independent credentials; the default Compose file continues to
provision only Streamlit. A local Podman smoke check connected noVNC to the
running desktop and displayed the app. An additional isolated synthetic desktop
reconnected after a browser reload; complete reconnection, actual network
isolation and accessibility remain unverified.
The desktop shares a session between browser connections; loopback is not user
authentication. Mermaid preview uses the shared API and an isolated
renderer included in default Compose; source is retained when a preview fails.
A local Podman deployment passed authenticated rendering and isolation checks,
and the user observed a preview in both frontends. The user considers the
visual review complete for the current scope; these checks do not establish
accessibility or support for other container engines.
An isolated probe of Avalonia.Controls.WebView 11.4.0 with WebKitGTK made a
loopback request despite cancelling navigation, so it is not included.
The desktop image pins .NET image digests and an Ubuntu package snapshot and
restores the Linux NuGet graph in locked mode. A technical license inventory
was completed for the inspected local images; dependency advisories and
redistribution obligations remain as documented in the deployment guide.
The client binds submitted jobs to the session used for the request, and a
late expiry response cannot clear a newer session. This does not establish
complete reconnect, concurrent-session, or end-to-end lifecycle reliability.

The implemented shared `ui-gateway` uses loopback `APP_PORT` (default 8501):
`/` is the chooser, `/streamlit/` is Streamlit, and `/avalonia/` reaches
noVNC through the optional overlay's private `desktop-backplane`. When the
desktop is unavailable, the redirected noVNC page request is expected to return
HTTP 503; optional-service downtime was not tested. There is no separate desktop
gateway service or `AVALONIA_PORT`, and future frontend routes are not
implemented. Both frontends share one browser origin, not isolation. The
desktop is one unauthenticated shared session; local browser connections can
see and control it. The rebuilt gateway and Streamlit were repeatedly deployed
in a local Podman project. Live frontends and Mermaid rendering were tested;
real-model quality, optional-service downtime and formal comprehensive
end-to-end behavior remain separate verification areas.
An older deployment requires rebuilding and recreation; see the
[smoke-check evidence and interruption warnings](../../deployment.md#optional-avalonia-desktop).

On 2026-12-21, an isolated noVNC fixture exercised synthetic indexing, model
loading, an answer, cancellation, index refresh, browser reload and session
expiry. A later image also displayed invalid-citation and incomplete-excerpt
warnings. These checks used a simulated API and a test-only loopback proxy, not
the production gateway or real-model inference. A 620-by-700 native window and
a 390-by-844 browser viewport were inspected; browser scaling is not native
mobile support. A later isolated reproduction traced a Ctrl+A failure to
Playwright's uppercase key synthesis through noVNC; native X11 Ctrl+A and
Playwright `Control+a` worked. The original attempt and physical-keyboard
behavior remain unverified. A further isolated desktop triggered synthetic
indexing through the real API, while direct API checks covered synthetic model,
answer, citation, refresh, ownership and cancellation behavior. This is not a
full browser-driven or real-model test. Screen-reader access, full keyboard
coverage and the remaining acceptance criteria still need validation.

Headless Avalonia tests exercise accessible names, keyboard focus order and
question-form geometry using synthetic state at several native window widths.
They do not verify a screen reader, physical keyboard or accessibility through
the noVNC canvas.

A Windows-only, opt-in noVNC fixture test also exercises a cited synthetic
answer, cancellation, cross-client index refresh, idle-session expiry, browser
reload and API reconnection. Browser viewport scaling does not establish
native narrow-layout support, and this test does not run in CI.

A later isolated run of the deployed image triggered real embedding and
indexing on a synthetic repository. Direct API checks with a small CPU model
returned a supported but uncited answer and the expected warning, observed an
index refresh across sessions, and cancelled during model response. This did
not verify answer presentation through the desktop, model quality, or actual
backend termination; see the [deployment evidence](../../deployment.md#optional-avalonia-desktop).

A subsequent isolated noVNC smoke check displayed a real-model answer, the
uncited-answer warning and a source path with line numbers. It did not establish
cited-answer quality or real-model cancellation and reconnect behavior.

The user reports personally running the desktop, loading/building the model
and comparing real-model queries with Streamlit. The user reports that
cancellation during an answer and reconnect both worked as expected, and that
Tab navigation works. Using noVNC, the user also reports Shift+Tab, visible
focus, dropdowns, expanders, Ask/Stop and errors worked with the keyboard
without a mouse. The user could not test a narrow screen. This is manual
user-reported evidence, separate from the automated and isolated checks above.
Further environment and scenario details were not specified; it does not
establish backend inference termination, screen-reader access or comprehensive
accessibility coverage. Screen-reader access and real-use narrow-window
accessibility remain untested and are deferred for the current noVNC workflow.
Earlier synthetic viewport and headless geometry checks do not establish either.

On 2026-12-22, the user shared screenshots showing a retrieved Mermaid preview
inside its source in both Streamlit and Avalonia. This confirms that presentation
for one example, not accessibility.
Later that day, a retry-enabled desktop image was deployed locally. Headless
tests exercised keyboard navigation and a successful retry. An isolated noVNC
fixture then automated a failure and retry, displayed a synthetic PNG, and
retained the original source; its failure and success screenshots were visually
inspected. This does not verify a manual retry against the real renderer.

### Outstanding work

- Remaining lifecycle, parity, error and real-model scenarios are not fully
  validated. Comprehensive end-to-end acceptance is deferred for the current
  noVNC workflow; synthetic checks do not complete that acceptance.
- Screen-reader access and real-use narrow-window accessibility are untested
  and deferred for the current noVNC workflow; they remain limitations rather
  than completed acceptance criteria.
- Extend Mermaid deployment, failure and visual-fidelity validation beyond the
  local Podman checks; retain the original source and unavailable fallback.
- Complete deployment and platform support assessment, remaining dependency
  advisory triage, applicable redistribution review, and acceptance checks below.

The current workspace adds a main-panel answer progress message using the
polled phase and elapsed time, plus Iterative model-call, literal-search and
stage details when supplied. Completed answers separate attribution, formatted
text, timings and expandable search details. Native formatting supports a
limited Markdown subset; unsupported syntax remains text, and links, images
and HTML are inactive. An isolated Windows/Podman noVNC fixture detected the
progress label, Retrieval phase, answer text and source using OCR. It did not
verify rendered formatting, real-model behavior or screen-reader access.
Existing screenshots and earlier deployment observations do not validate this
new presentation.

The [answer progress](../../ux/concepts/answer-progress.svg) and
[answer results](../../ux/concepts/answer-results.svg) concepts are illustrative
proposals, not screenshots or evidence of implementation.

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
  Browser["Local browser"] -->|"loopback APP_PORT"| Gateway["Shared UI gateway"]
  Gateway -->|"/streamlit/"| Streamlit["Streamlit"]
  Gateway -->|"/avalonia/ private desktop-backplane"| VNC["noVNC / websockify<br/>and VNC server"]
  VNC --> Display["Linux virtual display"]
  Display --> UI["Avalonia .NET app<br/>MVVM"]
  UI -->|"private authenticated HTTP"| API["Existing Python API<br/>single process"]
  Streamlit -->|"private authenticated HTTP"| API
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
  Both frontends use the shared gateway rather than distinct host ports.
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

These are component roles, not proof of a validated deployment. Select
compatible supported versions, pin external packages and images, and review
their licenses and security.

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
not .NET libraries. The Mermaid renderer must meet the isolation
and network restrictions described below before parity is claimed.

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
  The opt-in `compose.avalonia.yaml` overlay adds desktop provisioning; the
  default Compose provisions only Streamlit. Credential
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

- Use the shared loopback-only browser gateway and private desktop backplane,
  without publishing the API, raw VNC or virtual display. Keep the desktop on
  the private UI network and Ollama on its existing backend network.
- Restrict accepted HTTP Host and WebSocket Origin values to the intended
  local origins; reject untrusted origins, missing or malformed Origin on
  browser WebSocket upgrades, and rebinding attempts. Test both HTTP and
  WebSocket paths. The shared gateway implements Host and WebSocket Origin
  checks; do not assume Streamlit's Origin protection applies to noVNC.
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
