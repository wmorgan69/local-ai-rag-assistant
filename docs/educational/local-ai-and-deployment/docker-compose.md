# Docker Compose: services, storage and boundaries

Docker packages application processes and their dependencies into containers.
Compose describes how the services, mounts and networks fit together. A
container is not automatically a security guarantee; its configuration and
host environment matter.

## Read the project configuration

The default [`compose.yaml`](../../../deploy/docker/compose.yaml) describes:

| Item | Purpose |
|---|---|
| `streamlit` | Streamlit UI and authenticated API client; attached only to internal `ui` |
| `ui-gateway` | Non-root, read-only browser ingress: chooser at `/`, Streamlit at `/streamlit/` |
| `api` | Repository/index operations, retrieval and Ollama requests |
| `ollama` | Local answer-model service, contacted by the API |
| `mcp` profile | Optional stdio retrieval adapter, isolated from the network |
| Repository bind mount | Makes the configured repository available read-only |
| Named volumes | Persist indexes, embedding assets, Ollama models and saved chat history separately |

The Compose configuration publishes only the gateway, at
`127.0.0.1:${APP_PORT:-8501}:8080`, for both Docker and Podman. Streamlit has
no host-published port and remains on the internal `ui` network, without direct
ingress/egress. The gateway joins `ui` and `ui-ingress` and has no credential,
repository or data mounts. The Podman override contains volume and initializer
settings. The optional [Avalonia overlay](../../../deploy/docker/compose.avalonia.yaml)
adds a desktop behind `/avalonia/` via noVNC on a private `desktop-backplane`;
it does not add a separate port or gateway service. Without the desktop, the
route is expected to redirect to a noVNC page request that returns HTTP 503;
optional-service downtime was not tested. Future frontend routes are not implemented.
Both frontends share one browser origin, not isolation. The desktop is one
unauthenticated shared session, and loopback is not user authentication.
A live Windows Podman deployment passed landing-page, Streamlit and noVNC
smoke checks, and repeated deployments exercised both frontends and Mermaid
rendering. Docker Desktop/Docker Engine runtime deployment remains separately
untested. Older deployments need rebuilding and recreation. See the
[evidence and overlay commands](../../deployment.md#optional-avalonia-desktop).
Docker Engine 28.0.0 or
newer remains required for loopback publication. The UI has no authentication
and must not be exposed to untrusted networks. Ollama has no host port in the
base file. An
[optional override](../../../deploy/docker/compose.ollama-local.yaml) enables
loopback access for host clients. Host and virtualization behavior must still
be verified; see the [VS Code guide](../../how-to-guide/vscode-ollama.md).

The optional MCP container uses `network_mode: none`, read-only data mounts
and a read-only root filesystem with a restricted temporary filesystem.
These settings support the adapter's read-only design but do not make
retrieved repository content trustworthy.

```mermaid
flowchart TD
accTitle: Docker and Podman UI, API and Ollama boundaries
accDescr: The host browser reaches the loopback-published UI gateway. It routes Streamlit traffic over internal ui and, when the optional overlay is enabled, noVNC traffic to the desktop over a private backplane. Both clients use the authenticated API, which reads the repository through a read-only mount and contacts Ollama.
    Browser[Host browser] -->|127.0.0.1:APP_PORT to :8080| Gateway[UI gateway]
    Gateway -->|/streamlit/ HTTP and WebSocket| Streamlit[Streamlit app]
    Gateway -.->|/avalonia/ private desktop-backplane| Desktop[Optional noVNC desktop]
    Streamlit -->|Authenticated HTTP| API[FastAPI service]
    Desktop -.->|Authenticated HTTP| API
    Repository[Repository bind mount] -->|Read-only| API
    API -->|Backend Compose network| Ollama[Ollama service]
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

```mermaid
flowchart TD
accTitle: MCP service boundaries
accDescr: An MCP client communicates over stdio with the optional adapter, which has read-only repository and index access and no network connection.
    Client[MCP client] -->|stdio| MCP
    Data[Repository and index data] -->|Read-only mounts| MCP[Optional MCP adapter]
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

These conceptual views omit some mounts and volumes. The MCP connection shown
is stdio, not a network route to Ollama; consult the Compose files for the
complete configuration.

### Worked example: follow a connection

In the base configuration, the API has the environment setting
`OLLAMA_URL: http://ollama:11434`. Here `ollama` is the Compose service name
used by the API on its backend network; it is not a request to publish port
11434 on the host. The UI port mapping, by contrast, explicitly begins with
`127.0.0.1`, which is the intended host-loopback binding.

The optional host-access override is a separate choice. Read its settings and
the platform limitations before enabling it; do not assume that a container
service name is directly usable as a host address.

## Persistence and lifecycle

A container can be recreated while its named volumes retain data. Conversely,
removing a volume can destroy its stored data. The repository bind mount
refers to a configured host path rather than a copy created by the container.
Do not remove volumes or modify someone else's services just to follow this
guide.

The startup instructions and operational caveats belong in the
[deployment guide](../../deployment.md). Initial model downloads require
network access; a configured local setup does not by itself prove that every
connected client uses a local model.

## Review questions

<details><summary>What does Compose describe?</summary>

> Compose describes services and how their configuration, networks and storage
> fit together. It defines the desired arrangement; it does not by itself prove
> that a particular deployment is working.

</details>

<details><summary>What does the repository bind mount provide?</summary>

> It makes the configured host repository available read-only to the application.
> The API can read eligible files for indexing without being given write access
> to the mounted repository.

</details>

<details><summary>Where is the base UI port bound?</summary>

> To `127.0.0.1`; the unauthenticated UI should not be exposed to untrusted
> networks. Loopback restricts the listening interface but does not authenticate
> local users.

</details>

<details><summary>Does <code>http://ollama:11434</code> mean the port is published on the host?</summary>

> No. `ollama` is the Compose service name used by the API on its network.
> An internal service address does not itself create a host port mapping.

</details>

<details><summary>What does the optional Ollama host-access override change?</summary>

> It enables host-loopback access; platform and virtualization behavior must
> still be verified. Treat this as a separate opt-in rather than assuming the
> base configuration exposes Ollama.

</details>

<details><summary>How is MCP&#x27;s network access configured?</summary>

> The optional service uses `network_mode: none`; its client communicates over
> stdio. The client can still decide how to use returned excerpts, including
> whether to send them to a model.

</details>

<details><summary>What do the named volumes persist?</summary>

> Index data, embedding assets and Ollama model data are persisted separately.
> They can outlive a container restart and should be handled according to the
> sensitivity and recovery needs of their contents.

</details>

<details><summary>Why should volume removal be deliberate?</summary>

> Removing a volume can destroy its stored data; do not remove another user's
> resources. Inspect the specific volume and its owner before any cleanup.

</details>

<br>

## Further reading

- [Docker Compose: how Compose works](https://docs.docker.com/compose/intro/compose-application-model/)
  introduces service definitions, networks and persistent volumes.
