# Avalonia desktop frontend and API client

The partially implemented Avalonia frontend lives in
[`apps/dotnet-avalonia`](../../../apps/dotnet-avalonia/). It is a .NET desktop
application, not a browser-based UI: in the container deployment, the browser
displays and controls its Linux window through noVNC.

![Avalonia desktop showing a ready repository, a question and an installed but not loaded model.](../../screenshots/avalonia/ui-desktop.png)

This user-provided capture of a running desktop does not show a model answer
or demonstrate end-to-end feature parity.

## Architecture and configuration

The desktop calls the existing authenticated Python API; it does not scan
repositories, read indexes or call Ollama directly. Its MVVM views bind to
[`MainViewModel`](../../../apps/dotnet-avalonia/AvaloniaApp/ViewModels/MainViewModel.cs),
which orchestrates API requests through
[`RagApiClient`](../../../apps/dotnet-avalonia/AvaloniaApp/Api/RagApiClient.cs).
The API owns repository, indexing, retrieval and model operations.

The client uses `RAG_API_URL` (default `http://api:8000`) and requires
`RAG_API_TOKEN_FILE`, a restricted file containing its dedicated token.
In Compose the token is mounted read-only at
`/run/secrets/avalonia_api_token`; it is separate from the Streamlit token.
Do not embed credentials in screenshots, configuration examples or logs.

The client creates an API session using its bearer token and includes
`X-Session-ID` and `X-Session-Credential` on session-bound operations. Its
HTTP handler disables ambient proxies and redirects, uses a 10-second timeout,
limits requests to 64 KiB and responses to 1 MiB, and rejects duplicate JSON
properties. The [API guide](../api.md) describes the server contract and
limits.

### Answer request sequence

The view model submits an answer through `RagApiClient` and polls the
session-bound API job. The desktop presents progress and binds the terminal
answer and sources; it does not perform retrieval or model work itself.

```mermaid
sequenceDiagram
    accTitle: Avalonia answer job sequence
    accDescr: The view model establishes or reuses an authenticated API session, submits an answer job through RagApiClient, and polls the session-bound job while the API worker performs the answer work. Progress and the terminal answer are exposed through view-model properties bound to the desktop view.
    actor User
    participant View as Avalonia view
    participant VM as MainViewModel
    participant Client as RagApiClient
    participant API as Authenticated Python API
    participant Worker as API answer worker
    VM->>Client: EnsureSessionAsync()
    opt No API session exists
        Client->>API: POST /v1/sessions (bearer token)
        API-->>Client: Session ID and session credential
    end
    Client-->>VM: Session established
    VM-->>View: Update bound connection state
    User->>View: Submit question
    View->>VM: AskAsync()
    VM->>Client: SubmitAnswerAsync(question, scope, model, method)
    Client->>API: POST /v1/answer-jobs (bearer and session headers)
    API->>Worker: Queue answer job
    API-->>Client: Job ID and initial state
    Client-->>VM: Job response
    par API answer work
        Worker->>API: Update progress and store terminal result
    and View model polls
        loop Until terminal job state
            VM->>Client: GetJobAsync(jobId)
            Client->>API: GET /v1/jobs/{jobId} (session headers)
            API-->>Client: Current state, progress, or terminal result
            Client-->>VM: Job response
            VM-->>View: Update progress properties
        end
    end
    VM-->>View: Render terminal answer, sources, or failure
```

## Jobs and presentation

The view model submits index, model-load and answer jobs, polls their progress
and provides cooperative cancellation. Job references are bound to their
owning session. A lost session cannot recover another session's jobs, and an
uncertain submission is reported rather than silently replayed. The client
periodically refreshes repository, model and global index-build status. The
global status does not identify a build's owner or repository.

The interface presents repository and index readiness, model availability,
search method, question, answer and source excerpts. It offers Semantic,
Keyword, Hybrid, Iterative and experimental repository Agent; repository-free
context and richer Agent display parity are not currently offered. It retains a previous
answer when a later attempt fails and warns when the displayed answer is stale.
While answering, the main panel shows the polled phase and elapsed time and,
for Iterative searches, available model-call and literal-search counts and stage.
For Agent, it shows bounded decision and tool counts and the action trace,
including an incomplete-trace notice on failure.
Completed answers show attribution, timings and expandable search details.
Answer text supports limited native formatting (headings, bold, emphasis,
inline and fenced code, and unordered list markers). Unsupported Markdown may
remain literal. Answer text and excerpts never execute HTML, open links or load
images. An isolated noVNC fixture detected the progress label, Retrieval phase,
answer text and source using OCR; rendered formatting, real-model behavior and
screen-reader access remain unverified. Mermaid previews appear within their
source, whose collapsed header marks diagrams, including those beyond the preview
limit. Diagrams in model answers are not previewed in Avalonia. Previews use the shared
API and default Compose includes an isolated renderer; original
source text is retained on failure. See the
[deployment guide](../../deployment.md#mermaid-renderer) for validation limits.
An unavailable or invalid preview exposes **Retry preview** within its source;
the original excerpt remains available while retrying.
Image-decoding and accessibility validation remain incomplete. Citation presence
does not establish that an answer is correct. The client warns if no citation
number matches a listed source and marks excerpts reported as potentially
incomplete; invalid completeness metadata also produces a warning. Citation
marker detection ignores common code spans and fenced blocks but is only a
heuristic: quoted markers or unsupported Markdown can still be counted, and
neither a marker nor a matching quotation proves support.

The repository selector shows the repository label; separate badges and an
expandable, bounded details area report readiness and skipped files. The
header's application menu offers API retry, connection details, help and
about information. Retry can reload configuration after failed initialization,
but does not recover jobs from a lost session or reload a rotated credential
after an established session.

The native layout stacks the sidebar and main panel when its window is narrower
than 850 pixels. A narrow browser viewport may instead scale or scroll the
remote desktop; this is not a claim of native mobile support.

![Avalonia question panel using synthetic fixture data.](../../screenshots/avalonia/ui-question-panel.png)

## Container and security boundary

The [desktop overlay](../../../deploy/docker/compose.avalonia.yaml) starts the
app with Xvfb, x11vnc and websockify/noVNC. The shared gateway exposes
`/avalonia/` on the loopback-bound application port and forwards to the
desktop over a private backplane; raw VNC and the API are not published by
this overlay. The desktop runs as a non-root user with a read-only root
filesystem, dropped capabilities, no-new-privileges and temporary writable
storage.

There is **one shared desktop and API session per desktop instance**. Local
browser connections can see and control the same session. Loopback and gateway
Host/Origin checks are not user authentication, and the route must not be
exposed to untrusted networks.

The image uses pinned .NET image digests, a frozen Ubuntu package snapshot and
a locked Linux NuGet restore. Frozen dependencies require regular advisory
review and updates; complete dependency security and license review remains
outstanding.

## Verification and related documentation

The desktop has focused synthetic API and view-model tests in
[`tests/apps/dotnet-avalonia`](../../../tests/apps/dotnet-avalonia/). A local
Podman deployment has passed process, health, gateway and noVNC WebSocket
smoke checks. An isolated synthetic noVNC session exercised several workflows
and browser reload; see the [validation evidence](../../deployment.md#optional-avalonia-desktop).
An isolated real-model test also triggered indexing from the deployed image
and exercised answers directly through the API. It did not verify answer
presentation through the desktop. These checks and screenshots do not prove
model quality, complete reconnect behavior, accessibility or full Streamlit
parity. The desktop screenshot is a user-provided capture of the running UI;
the question-panel screenshot uses a synthetic fixture.

- [Deployment, setup and limitations](../../deployment.md#optional-avalonia-desktop)
- [Avalonia frontend specification](../../plans/frontends/dotnet-avalonia-desktop-spec.md)
- [Avalonia UX reference](../../ux/frontends/dotnet-avalonia/README.md)
- [Streamlit frontend and API client](streamlit.md)
- [Dependency lock and build commands](../../../apps/dotnet-avalonia/README.md)
