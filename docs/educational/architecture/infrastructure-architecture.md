# Infrastructure architecture

This guide explains where the assistant runs, how its services communicate and
where its data is stored. Read the
[application architecture guide](application-architecture.md) first for the
logical responsibilities of the UI, API, shared core and MCP adapter.

The diagrams describe the declared Compose configuration, not proof that every
engine, host or model has been validated. For operational details and current
limitations, see [Docker infrastructure](../../technical/docker-infrastructure.md)
and [deployment modes](../../deployment.md).

The [combined overview](../../diagrams/architecture/docker-compose.svg) connects the
frontend and infrastructure layers. The following diagrams show each layer
separately. They describe the implemented Compose configuration, including
the optional Avalonia overlay; full runtime validation remains
unverified. A [local Podman smoke check](../../deployment.md#optional-avalonia-desktop)
covered the gateway and frontend entry points. Future UIs are proposed and are
not present in Compose.

![Frontend ingress: one localhost gateway serves the landing page and routes /streamlit/ and optional /avalonia/ to their respective frontends.](../../diagrams/architecture/compose-frontend-ingress.svg)

![Shared backend and infrastructure used by Streamlit and the optional Avalonia desktop frontend.](../../diagrams/architecture/compose-backend-infrastructure.svg)

## Services and connections

The base Compose file defines Streamlit, an API, Ollama, a startup volume
initializer and a UI gateway. An MCP service is optional. The gateway is the
single browser entry point for both engines.

```mermaid
flowchart LR
accTitle: Simplified Compose infrastructure
accDescr: The browser reaches one loopback-published gateway, which serves the landing page and forwards Streamlit and optional Avalonia routes. The optional desktop connects to the gateway on an internal desktop backplane. Both frontends call the API on internal ui. The API contacts Ollama on backend, reads the repository and writes index and embedding volumes. Optional isolated MCP reads the repository, index and embedding cache.
    Browser[Browser]
    subgraph UI["Internal UI network"]
        Gateway[Non-root read-only UI gateway]
        Streamlit[Streamlit]
        Desktop[Optional Avalonia desktop]
        API[API]
        Gateway -->|/streamlit/ HTTP and WebSocket| Streamlit
        Streamlit -->|Authenticated HTTP| API
        Desktop -->|Authenticated HTTP| API
    end
    Browser -->|127.0.0.1:APP_PORT → :8080| Gateway
    Gateway -.->|/avalonia/ via internal desktop-backplane| Desktop
    API <-->|Backend network| Ollama[Ollama]
    API -->|Read only| Repo[Repository mount]
    API -->|Read and write| Index[(Index volume)]
    API -->|Read and write| Cache[(Embedding cache)]
    Ollama --> Models[(Ollama model volume)]
    MCP[Optional MCP service] -->|Read only| Repo
    MCP -->|Read only| Index
    MCP -->|Read only| Cache
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

The API belongs to both `ui` and `backend` networks. The gateway also joins a
separate `ui-ingress` network and has no credential, repository or data mounts.
The Avalonia overlay attaches the gateway and desktop to an internal
`desktop-backplane` network, without publishing another host port.
The Podman override contains volume and initializer settings. This topology
addresses the fact that Docker does not publish a Streamlit host port from an
internal-only network. Docker Engine 28.0.0 or newer remains required for
loopback-published ports. The diagram omits the initializer and credential volumes,
which are described below.

| Service | Infrastructure role |
|---|---|
| Streamlit (`streamlit`) | Serves the browser UI and calls the API. |
| API (`api`) | Accesses the repository and indexes, and sends model requests to Ollama. |
| Ollama (`ollama`) | Serves answer models to the API. |
| Initializer (`volume-init`) | Checks data volume access and prepares or validates API credentials before API startup. |
| MCP (`mcp`, optional) | Serves a client over stdio with read-only repository and index access, without a Compose network. |
| Gateway (`ui-gateway`, base configuration) | The only published UI service; serves the landing page and forwards browser HTTP and WebSocket traffic to the frontends. |
| Avalonia desktop (`avalonia-desktop`, optional overlay) | Desktop display; calls the API on `ui` and reaches the gateway through `desktop-backplane`. |
| Avalonia initializer (`avalonia-credentials-init`, optional overlay) | Prepares the separate desktop token and combined API verifier. |

## Ingress and networks

The Compose configuration publishes only the gateway on
`127.0.0.1:${APP_PORT:-8501}:8080`; `APP_PORT` changes the host port.
Streamlit has no published port. It is attached only to internal `ui` and has
no direct ingress/egress; the gateway joins `ui` and `ui-ingress`. It serves
the landing page at `/`, forwards `/streamlit/` to `streamlit:8501` and
forwards `/avalonia/` to the optional `desktop-display:6080` over
`desktop-backplane`. It dynamically resolves upstreams and returns 503 when
one is unavailable. The overlay adds no published port. The gateway runs
read-only and non-root, has no repository, index, model or credential mounts,
and does not join `backend`.
The Podman override provides volume and initializer settings.

The gateway is **not authentication**. The UI is a local development interface,
not a public service. Keep it off untrusted networks and verify loopback
forwarding on the actual host, especially with Podman or VM-backed engines.

The `ui` network is declared internal and carries gateway-to-Streamlit and
frontend-to-API requests. The optional desktop also joins the internal
`desktop-backplane` for gateway-to-display traffic.
The API also joins `backend` to contact Ollama; `backend` is not declared
internal. Neither API nor Ollama has a published host port in the base
configuration. An explicit Ollama opt-in changes host exposure; see the
[VS Code Ollama guide](../../how-to-guide/vscode-ollama.md).

## Storage and credentials

In local repository mode, the API reads a configured repository through a
read-only mount. Streamlit mounts its dedicated chat-history volume and its
read-only API credential; it does not mount the repository, indexes or embedding
cache. The optional MCP
service mounts the repository, indexes and embedding cache read-only; it does
not build indexes.

| Named volume | Purpose |
|---|---|
| `index-data` | Published index generations and metadata; these can contain source text. |
| `embedding-models` | Embedding model cache. |
| `ollama-models` | Ollama model files. |
| `chat-history` | Streamlit's opt-in saved SQLite chat transcripts. |
| `api-secrets` | API verifier material. |
| `streamlit-secrets` | Streamlit API bearer token. |
| `avalonia-api-secrets` | Optional overlay's combined API verifier material. |
| `desktop-secrets` | Optional Avalonia API bearer token. |

Before the API starts, the network-isolated initializer checks data-volume
permissions and creates or validates the credential pair in the two separate
credential volumes. The API mounts the verifier volume read-only; Streamlit
mounts the token volume read-only. Missing halves, mismatches or insecure
credential files block startup. The optional network-isolated
`avalonia-credentials-init` reads the base credential volumes and prepares a
separate desktop token and combined verifier. The desktop and API mount their
respective overlay credential volumes read-only. API sessions and jobs are
separate in-memory state and do not survive an API restart.

Named volumes persist across ordinary container restarts and Compose `down`.
Removing volumes can delete indexes, models or credentials; do not use
`down --volumes` as a routine restart or credential reset. Protect indexes like
repository source and follow the
[credential provisioning and recovery guide](../../deployment.md#api-credential-provisioning)
for limitations and recovery.

## Optional deployment changes

- **Managed Git:** an explicit sync service writes a separate repository
  volume; the API and MCP mounts remain read-only. Startup and questions do
  not automatically fetch repository changes.
- **GPU:** engine-specific overrides configure Ollama acceleration;
  embeddings remain CPU-only. GPU availability must be verified on the host.
- **Avalonia:** the overlay adds the desktop, separate credentials
  and internal desktop backplane to the shared gateway, without another UI port.
- **Ollama host access:** a separate opt-in publishes Ollama on loopback for
  local VS Code integration. It is not part of the base configuration and
  requires the host and engine checks in the linked guide.

Repository text and model output remain untrusted. MCP clients decide how to
use excerpts and may send them to a cloud model. The Compose configuration
does not establish full Docker/browser end-to-end support or model quality;
check the [API verification status](../../technical/api.md#verification-status-and-limitations)
and [MCP deployment status](../../deployment.md#mcp-retrieval) before relying
on a particular setup.

## Explore the configuration

1. Find services, networks and volumes in
   [base Compose](../../../deploy/docker/compose.yaml).
2. Inspect the [gateway configuration](../../../deploy/docker/gateway/nginx.conf)
   and compare the [Avalonia overlay](../../../deploy/docker/compose.avalonia.yaml)
   and [Podman credential-volume override](../../../deploy/podman/compose.podman-volumes.yaml).
3. Find the read-only application mount and the explicit sync service in the
   [managed Git override](../../../deploy/docker/compose.git.yaml).
4. Follow credential and data-volume initialization in
   [volume initialization](../../../packages/python/src/rag_repo/api/volume_init.py).

These are reading exercises; do not start services or change volumes just to
follow them.

## Review questions

<details><summary>How does browser ingress work in the base Docker and Podman configurations?</summary>

> Both configurations publish only the loopback gateway at host `APP_PORT` to
> gateway port 8080. It forwards HTTP and WebSocket traffic to Streamlit on
> `streamlit:8501` under `/streamlit/`; `/` is the landing page and
> `/avalonia/` reaches the optional desktop through the internal backplane.
> Neither frontend has a host-published port.

</details>

<details><summary>Does the gateway authenticate users?</summary>

> No. It forwards HTTP and WebSocket traffic. The UI is not public
> authentication, and Streamlit separately authenticates to the API. Loopback
> binding limits exposure but does not identify who is using the UI.

</details>

<details><summary>Which service connects the UI and backend networks?</summary>

> The API joins both networks. The UI network is internal; the backend network
> is not declared internal. The API can therefore receive UI requests and reach
> backend services without publishing those services' ports to the host.

</details>

<details><summary>Are the API and Ollama ports published to the host by default?</summary>

> No. Neither has a host-published port in the base configuration. Ollama host
> access requires a separate opt-in and verification of platform-specific
> forwarding behavior.

</details>

<details><summary>Which services can write the published index?</summary>

> The API mounts the index volume read-write and builds indexes. The initializer
> also mounts it for startup checks; optional MCP mounts it read-only. MCP can
> search a compatible published index but does not publish a new one.

</details>

<details><summary>Why protect index volumes as carefully as repository source?</summary>

> Published indexes can contain source text, even though they are stored
> separately from the repository. Treat index volumes and their backups as
> potentially sensitive source material.

</details>

<details><summary>How are Streamlit and API credentials separated?</summary>

> The initializer prepares or validates separate credential volumes. Streamlit
> mounts its bearer token read-only; the API mounts verifier material read-only.
> The optional desktop has its own token and a combined verifier for the API.

</details>

<details><summary>What persists when the API restarts?</summary>

> Named-volume data persists, including indexes, models and credentials.
> In-memory API sessions and jobs do not survive the restart. Clients must
> establish a new session rather than assuming old job references remain valid.

</details>

<details><summary>Does managed Git make the API repository mount writable?</summary>

> No. A separate, explicitly invoked sync service writes the managed repository
> volume; the API and MCP still mount it read-only. That separation allows
> retrieval without granting those services write access to the repository.

</details>

<details><summary>Does the Compose diagram prove a deployment is fully verified?</summary>

> No. It describes configuration. Host networking, deployment paths and model
> behavior require the checks and limitations in the linked operational guides.

</details>
