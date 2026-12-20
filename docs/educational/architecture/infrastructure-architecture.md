# Infrastructure architecture

This guide explains where the assistant runs, how its services communicate and
where its data is stored. Read the
[application architecture guide](application-architecture.md) first for the
logical responsibilities of the UI, API, shared core and MCP adapter.

The diagrams describe the declared Compose configuration, not proof that every
engine, host or model has been validated. For operational details and current
limitations, see [Docker infrastructure](../../technical/docker-infrastructure.md)
and [deployment modes](../../deployment.md).

## Services and connections

The base Compose file defines Streamlit, an API, Ollama, a startup volume
initializer and a UI gateway. An MCP service is optional. The gateway is the
single browser entry point for both engines.

```mermaid
flowchart LR
accTitle: Simplified Compose infrastructure
accDescr: The browser reaches a non-root, read-only gateway published on loopback for both Docker and Podman. The gateway joins internal ui and ui-ingress and forwards HTTP and WebSocket traffic to Streamlit, which has no host-published port and remains attached only to internal ui. Streamlit calls the API there. The API and Ollama communicate on the separate backend network. The API reads a repository mount and reads and writes index and embedding volumes. Ollama has a model volume. Optional isolated MCP reads the repository, index and embedding cache.
    Browser[Browser]
    subgraph UI["Internal UI network"]
        Gateway[Non-root read-only UI gateway]
        Streamlit[Streamlit]
        API[API]
        Gateway -->|HTTP and WebSocket| Streamlit
        Streamlit -->|Authenticated HTTP| API
    end
    Browser -->|127.0.0.1:APP_PORT → :8080| Gateway
    API <-->|Backend network| Ollama[Ollama]
    API -->|Read only| Repo[Repository mount]
    API -->|Read and write| Index[(Index volume)]
    API -->|Read and write| Cache[(Embedding cache)]
    Ollama --> Models[(Ollama model volume)]
    MCP[Optional MCP service] -->|Read only| Repo
    MCP -->|Read only| Index
    MCP -->|Read only| Cache
```

The API belongs to both `ui` and `backend` networks. The gateway also joins a
separate `ui-ingress` network and has no credential, repository or data mounts.
The Podman override contains volume and initializer settings. This topology
addresses the fact that Docker does not publish a Streamlit host port from an
internal-only network. Docker Engine 28.0.0 or newer remains required for
loopback-published ports. The diagram omits the initializer and credential volumes,
which are described below.

| Service | Infrastructure role |
|---|---|
| Streamlit (`app`) | Serves the browser UI and calls the API. |
| API (`api`) | Accesses the repository and indexes, and sends model requests to Ollama. |
| Ollama (`ollama`) | Serves answer models to the API. |
| Initializer (`volume-init`) | Checks data volume access and prepares or validates API credentials before API startup. |
| MCP (`mcp`, optional) | Serves a client over stdio with read-only repository and index access, without a Compose network. |
| Gateway (`ui-gateway`, base configuration) | The only published UI service; forwards browser HTTP and WebSocket traffic to Streamlit. |

## Ingress and networks

The Compose configuration publishes only the gateway on
`127.0.0.1:${APP_PORT:-8501}:8080`; `APP_PORT` changes the host port.
Streamlit has no published port. It is attached only to internal `ui` and has
no direct ingress/egress; the gateway joins `ui` and `ui-ingress` and forwards
HTTP/WebSocket requests to `app:8501`. It runs read-only and non-root, has no
repository, index, model or credential mounts, and does not join `backend`.
The Podman override provides volume and initializer settings.

The gateway is **not authentication**. The UI is a local development interface,
not a public service. Keep it off untrusted networks and verify loopback
forwarding on the actual host, especially with Podman or VM-backed engines.

The `ui` network is declared internal and carries gateway-to-Streamlit and
Streamlit-to-API requests.
The API also joins `backend` to contact Ollama; `backend` is not declared
internal. Neither API nor Ollama has a published host port in the base
configuration. An explicit Ollama opt-in changes host exposure; see the
[VS Code Ollama guide](../../how-to-guide/vscode-ollama.md).

## Storage and credentials

In local repository mode, the API reads a configured repository through a
read-only mount. Streamlit does not mount the repository, indexes or embedding
cache. The optional MCP service mounts those three read-only; it does not build
indexes.

| Named volume | Purpose |
|---|---|
| `index-data` | Published index generations and metadata; these can contain source text. |
| `embedding-models` | Embedding model cache. |
| `ollama-models` | Ollama model files. |
| `api-secrets` | API verifier material. |
| `streamlit-secrets` | Streamlit API bearer token. |

Before the API starts, the network-isolated initializer checks data-volume
permissions and creates or validates the credential pair in the two separate
credential volumes. The API mounts the verifier volume read-only; Streamlit
mounts the token volume read-only. Missing halves, mismatches or insecure
credential files block startup. API sessions and jobs are separate in-memory
state and do not survive an API restart.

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
2. Inspect the [gateway configuration](../../../deploy/docker/ui-gateway.conf)
   and compare the [Podman credential-volume override](../../../deploy/docker/compose.podman-volumes.yaml).
3. Find the read-only application mount and the explicit sync service in the
   [managed Git override](../../../deploy/docker/compose.git.yaml).
4. Follow credential and data-volume initialization in
   [volume initialization](../../../packages/python/src/rag_repo/api/volume_init.py).

These are reading exercises; do not start services or change volumes just to
follow them.

## Review questions

<div>
<strong>1. How does browser ingress work in the base Docker and Podman configurations?</strong>
<details><summary aria-label="Show answer to question 1: How does browser ingress work in the base Docker and Podman configurations?" title="Show answer to question 1: How does browser ingress work in the base Docker and Podman configurations?">&#8203;</summary>

Both configurations publish only the loopback gateway at host `APP_PORT` to
gateway port 8080. It forwards HTTP and WebSocket traffic to Streamlit on
`app:8501`; Streamlit itself has no host-published port.

</details>
</div>

<div>
<strong>2. Does the gateway authenticate users?</strong>
<details><summary aria-label="Show answer to question 2: Does the gateway authenticate users?" title="Show answer to question 2: Does the gateway authenticate users?">&#8203;</summary>

No. It forwards HTTP and WebSocket traffic. The UI is not public
authentication, and Streamlit separately authenticates to the API.

</details>
</div>

<div>
<strong>3. Which service connects the UI and backend networks?</strong>
<details><summary aria-label="Show answer to question 3: Which service connects the UI and backend networks?" title="Show answer to question 3: Which service connects the UI and backend networks?">&#8203;</summary>

The API joins both networks. The UI network is internal; the backend network
is not declared internal.

</details>
</div>

<div>
<strong>4. Are the API and Ollama ports published to the host by default?</strong>
<details><summary aria-label="Show answer to question 4: Are the API and Ollama ports published to the host by default?" title="Show answer to question 4: Are the API and Ollama ports published to the host by default?">&#8203;</summary>

No. Neither has a host-published port in the base configuration. Ollama host
access requires a separate opt-in.

</details>
</div>

<div>
<strong>5. Which services can write the published index?</strong>
<details><summary aria-label="Show answer to question 5: Which services can write the published index?" title="Show answer to question 5: Which services can write the published index?">&#8203;</summary>

The API mounts the index volume read-write and builds indexes. The initializer
also mounts it for startup checks; optional MCP mounts it read-only.

</details>
</div>

<div>
<strong>6. Why protect index volumes as carefully as repository source?</strong>
<details><summary aria-label="Show answer to question 6: Why protect index volumes as carefully as repository source?" title="Show answer to question 6: Why protect index volumes as carefully as repository source?">&#8203;</summary>

Published indexes can contain source text, even though they are stored
separately from the repository.

</details>
</div>

<div>
<strong>7. How are Streamlit and API credentials separated?</strong>
<details><summary aria-label="Show answer to question 7: How are Streamlit and API credentials separated?" title="Show answer to question 7: How are Streamlit and API credentials separated?">&#8203;</summary>

The initializer prepares or validates separate credential volumes. Streamlit
mounts its bearer token read-only; the API mounts verifier material read-only.

</details>
</div>

<div>
<strong>8. What persists when the API restarts?</strong>
<details><summary aria-label="Show answer to question 8: What persists when the API restarts?" title="Show answer to question 8: What persists when the API restarts?">&#8203;</summary>

Named-volume data persists, including indexes, models and credentials.
In-memory API sessions and jobs do not survive the restart.

</details>
</div>

<div>
<strong>9. Does managed Git make the API repository mount writable?</strong>
<details><summary aria-label="Show answer to question 9: Does managed Git make the API repository mount writable?" title="Show answer to question 9: Does managed Git make the API repository mount writable?">&#8203;</summary>

No. A separate, explicitly invoked sync service writes the managed repository
volume; the API and MCP still mount it read-only.

</details>
</div>

<div>
<strong>10. Does the Compose diagram prove a deployment is fully verified?</strong>
<details><summary aria-label="Show answer to question 10: Does the Compose diagram prove a deployment is fully verified?" title="Show answer to question 10: Does the Compose diagram prove a deployment is fully verified?">&#8203;</summary>

No. It describes configuration. Host networking, deployment paths and model
behavior require the checks and limitations in the linked operational guides.

</details>
</div>
