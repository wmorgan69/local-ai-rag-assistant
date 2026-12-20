# Docker Compose: services, storage and boundaries

Docker packages application processes and their dependencies into containers.
Compose describes how the services, mounts and networks fit together. A
container is not automatically a security guarantee; its configuration and
host environment matter.

## Read the project configuration

The default [`compose.yaml`](../../../deploy/docker/compose.yaml) describes:

| Item | Purpose |
|---|---|
| `app` | Streamlit UI and authenticated API client; attached only to internal `ui` |
| `ui-gateway` | Non-root, read-only browser ingress, forwarding HTTP/WebSockets to `app:8501` |
| `api` | Repository/index operations, retrieval and Ollama requests |
| `ollama` | Local answer-model service, contacted by the API |
| `mcp` profile | Optional stdio retrieval adapter, isolated from the network |
| Repository bind mount | Makes the configured repository available read-only |
| Named volumes | Persist indexes, embedding assets and Ollama model data separately |

The Compose configuration publishes only the gateway, at
`127.0.0.1:${APP_PORT:-8501}:8080`, for both Docker and Podman. Streamlit has
no host-published port and remains on the internal `ui` network, without direct
ingress/egress. The gateway joins `ui` and `ui-ingress` and has no credential,
repository or data mounts. The Podman override contains volume and initializer
settings. Docker Engine 28.0.0 or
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
accDescr: The host browser reaches the non-root, read-only loopback-published UI gateway in both Docker and Podman. The gateway forwards HTTP and WebSocket traffic to Streamlit, which has no host-published port and remains only on internal ui. Streamlit calls the authenticated API, which reads the repository through a read-only mount and contacts Ollama on the backend Compose network.
    Browser[Host browser] -->|127.0.0.1:APP_PORT to :8080| Gateway[UI gateway]
    Gateway -->|HTTP and WebSocket to app:8501| App[Streamlit app]
    App -->|Authenticated HTTP| API[FastAPI service]
    Repository[Repository bind mount] -->|Read-only| API
    API -->|Backend Compose network| Ollama[Ollama service]
```

```mermaid
flowchart TD
accTitle: MCP service boundaries
accDescr: An MCP client communicates over stdio with the optional adapter, which has read-only repository and index access and no network connection.
    Client[MCP client] -->|stdio| MCP
    Data[Repository and index data] -->|Read-only mounts| MCP[Optional MCP adapter]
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

Select a chevron to reveal the answer.

<div>
<strong>1. What does Compose describe?</strong>
<details><summary aria-label="Show answer to question 1: What does Compose describe?" title="Show answer to question 1: What does Compose describe?">&#8203;</summary>

Services and how their configuration, networks and storage fit together.

</details>
</div>

<div>
<strong>2. What does the repository bind mount provide?</strong>
<details><summary aria-label="Show answer to question 2: What does the repository bind mount provide?" title="Show answer to question 2: What does the repository bind mount provide?">&#8203;</summary>

It makes the configured host repository available read-only to the application.

</details>
</div>

<div>
<strong>3. Where is the base UI port bound?</strong>
<details><summary aria-label="Show answer to question 3: Where is the base UI port bound?" title="Show answer to question 3: Where is the base UI port bound?">&#8203;</summary>

To `127.0.0.1`; the unauthenticated UI should not be exposed to untrusted
networks.

</details>
</div>

<div>
<strong>4. Does <code>http://ollama:11434</code> mean the port is published on the host?</strong>
<details><summary aria-label="Show answer to question 4: Does http://ollama:11434 mean the port is published on the host?" title="Show answer to question 4: Does http://ollama:11434 mean the port is published on the host?">&#8203;</summary>

No. `ollama` is the Compose service name used by the API on its network.

</details>
</div>

<div>
<strong>5. What does the optional Ollama host-access override change?</strong>
<details><summary aria-label="Show answer to question 5: What does the optional Ollama host-access override change?" title="Show answer to question 5: What does the optional Ollama host-access override change?">&#8203;</summary>

It enables host-loopback access; platform and virtualization behavior must
still be verified.

</details>
</div>

<div>
<strong>6. How is MCP&#x27;s network access configured?</strong>
<details><summary aria-label="Show answer to question 6: How is MCP&#x27;s network access configured?" title="Show answer to question 6: How is MCP&#x27;s network access configured?">&#8203;</summary>

The optional service uses `network_mode: none`; its client communicates over
stdio.

</details>
</div>

<div>
<strong>7. What do the named volumes persist?</strong>
<details><summary aria-label="Show answer to question 7: What do the named volumes persist?" title="Show answer to question 7: What do the named volumes persist?">&#8203;</summary>

Index data, embedding assets and Ollama model data are persisted separately.

</details>
</div>

<div>
<strong>8. Why should volume removal be deliberate?</strong>
<details><summary aria-label="Show answer to question 8: Why should volume removal be deliberate?" title="Show answer to question 8: Why should volume removal be deliberate?">&#8203;</summary>

Removing a volume can destroy its stored data; do not remove another user's
resources.

</details>
</div>

<br>

## Further reading

- [Docker Compose: how Compose works](https://docs.docker.com/compose/intro/compose-application-model/)
  introduces service definitions, networks and persistent volumes.
