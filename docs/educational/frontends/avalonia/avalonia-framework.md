# Avalonia: desktop UI, bindings and API jobs

Avalonia is a .NET UI framework. This project uses it for a **partially
implemented** C# desktop frontend, not a second RAG engine. Start with
[C# fundamentals](../../languages/csharp/csharp-fundamentals.md) and the
[application architecture](../../architecture/application-architecture.md).
The [technical frontend guide](../../../technical/frontends/avalonia.md) is the
implementation reference; deployment, accessibility and full parity are not
established by this learning guide.

## From browser to desktop

The optional container deployment runs the native desktop on a Linux virtual
display. A browser displays and controls it through noVNC; the browser is not
the Avalonia app or a direct client of the Python API.

```mermaid
flowchart LR
accTitle: Avalonia frontend and the shared API
accDescr: A browser controls the optional Avalonia desktop via a remote display. The desktop view binds to a view model, which uses an HTTP API client. The Python API coordinates the shared RAG core and model operations.
    Browser[Browser] <-->|noVNC remote display| View[Avalonia view]
    View <-->|Bindings and commands| VM[View model]
    VM <--> Client[API client]
    Client <-->|Authenticated HTTP| API[Python API]
    API --> Core[Shared RAG core]
    API --> Model[Ollama]
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

This is a logical diagram, not a complete network or deployment diagram.
There is one shared desktop session per desktop instance: local browser
connections can see and control it. Loopback is not user authentication;
do not expose the interface to untrusted networks. See
[deployment and limitations](../../../deployment.md#optional-avalonia-desktop)
before trying the optional overlay.

## Views, view models and bindings

The project uses the Model-View-ViewModel (MVVM) pattern:

- The **view** describes controls and their bindings in
  [`MainWindow.axaml`](../../../../apps/dotnet-avalonia/AvaloniaApp/MainWindow.axaml).
- The **view model** holds presentation state and commands in
  [`MainViewModel`](../../../../apps/dotnet-avalonia/AvaloniaApp/ViewModels/MainViewModel.cs).
- The **API client** sends requests through
  [`RagApiClient`](../../../../apps/dotnet-avalonia/AvaloniaApp/Api/RagApiClient.cs).
  The Python API owns repository operations, indexing, retrieval and model work.

In the view, `Text="{Binding ConnectionStatus}"` connects a text control to
the view model's `ConnectionStatus` property. The window assigns a
`MainViewModel` as its data context in
[`MainWindow.axaml.cs`](../../../../apps/dotnet-avalonia/AvaloniaApp/MainWindow.axaml.cs).
When the property changes, the base view model raises a notification so a
bound control can update. Commands similarly connect controls to actions
without putting all workflow logic in the markup.

Compare this with [Streamlit's rerun and session-state model](../streamlit/streamlit-framework.md):
both present API results, but the frameworks update their UI differently.

### An MVVM binding example

These shortened excerpts follow the connection status from view model to view.
In `MainViewModel`, a backing field stores the text and the property delegates
updates to `SetProperty`:

```csharp
private string _connectionStatus = "Local / disconnected";

public string ConnectionStatus
{
    get => _connectionStatus;
    set => SetProperty(ref _connectionStatus, value);
}
```

`SetProperty`, inherited from [`BaseViewModel`](../../../../apps/dotnet-avalonia/AvaloniaApp/ViewModels/BaseViewModel.cs),
compares the old and new values. When they differ, it updates the field and
raises `PropertyChanged` with the property name. `CallerMemberName` supplies
that name from the property setter.

The view binds a control to that property:

```xml
<SelectableTextBlock Text="{Binding ConnectionStatus}" />
```

Because the window sets its data context to a `MainViewModel`, the binding
reads that instance's property. When application code changes the property,
the notification tells the binding to refresh the displayed text. The view
does not check the connection itself; the view model and API client handle
that work. The separate model layer represents application data and behavior;
the API client communicates with the backend rather than being the view.

## Follow an answer request

1. The user enters a question and selects Ask. The view binds to the view
   model's state and command.
2. The view model uses the authenticated API client to submit an answer job
   and poll its status. The API performs retrieval and model work; the desktop
   does not scan the repository or query Ollama directly.
3. The view model exposes progress, an answer or an error, and source
   information for the view. A cancellation request does not guarantee that
   inference has stopped immediately.
4. The reader checks cited excerpts and their surrounding source. A citation
   locates evidence; it does not prove that the answer is correct.

The client uses a dedicated credential and session. Do not copy tokens into
examples, logs or screenshots. See the [API contract](../../../technical/api.md)
and [frontend technical guide](../../../technical/frontends/avalonia.md) for
session behavior and error handling.

## Read and test the code

Follow `ConnectionStatus` from the view to the view model and then inspect
the API client. The focused tests under
[`tests/apps/dotnet-avalonia`](../../../../tests/apps/dotnet-avalonia/) use
controlled inputs; they do not prove real-model answer quality or
accessibility through noVNC. The
[frontend README](../../../../apps/dotnet-avalonia/README.md) lists the
current build and test commands and their prerequisites.

## Review questions

<details><summary>Why does the connection status control update when the property changes?</summary>

> The view model raises a property-change notification. The binding observes it
> and reads the updated property from the window's data context.

</details>

<details><summary>Does the browser run the Avalonia app in this deployment?</summary>

> No. Avalonia runs as a desktop application on a Linux virtual display; noVNC
> transmits the display and user input to and from the browser. The browser does
> not become a direct client of the Python API.

</details>

<details><summary>Which component owns repository indexing and retrieval?</summary>

> The Python API coordinates them through the shared RAG core, not the desktop.
> The desktop sends authenticated requests and presents results, keeping
> repository and index operations behind the API boundary.

</details>

<details><summary>Do two browser connections get independent desktops?</summary>

> No. Connections to one desktop instance share its desktop session and can see
> and control the same UI. Loopback access is not user authentication, so do not
> expose the desktop to untrusted networks.

</details>

## Further reading

- [Avalonia documentation](https://docs.avaloniaui.net/) explains the framework.
- [Avalonia specification](../../../plans/frontends/dotnet-avalonia-desktop-spec.md)
  distinguishes implemented work from remaining proposals.
- [Avalonia UX reference](../../../ux/frontends/dotnet-avalonia/README.md)
  describes desktop-specific design goals and limitations.
