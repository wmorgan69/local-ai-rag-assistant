# Docker Infrastructure

The application runs through Docker Compose from
[deploy/docker/compose.yaml](../../deploy/docker/compose.yaml).
The default configuration provides a Streamlit UI, a separate authenticated
FastAPI service, and an Ollama model server. The UI calls the API over the
`ui` Compose network; the API owns repository reads, index writes,
embeddings and Ollama requests.

## Base topology

![Combined shared gateway and frontend topology with private API, Ollama, credential initializers, persistent volumes and isolated read-only MCP service](../diagrams/architecture/docker-compose.svg)

For separate views of the implemented topology, see the
[shared localhost frontend ingress](../diagrams/architecture/compose-frontend-ingress.svg)
and [shared backend infrastructure](../diagrams/architecture/compose-backend-infrastructure.svg).
The Avalonia overlay is optional; proposed future UIs are absent.
These diagrams describe configuration, not completed runtime verification. A
[local Podman smoke check](../deployment.md#optional-avalonia-desktop) covered
the gateway and frontend entry points; authenticated Mermaid rendering was
checked separately.

The base Compose configuration routes both Docker and Podman browser traffic
through the existing `ui-gateway`. The gateway runs read-only and non-root,
connects to the internal `ui` and separate `ui-ingress` networks, and is the
only service with a published UI port:
`127.0.0.1:${APP_PORT:-8501}:8080`. It serves the landing page at `/` and
forwards HTTP and WebSocket traffic under `/streamlit/` to `streamlit:8501`.
It dynamically resolves upstreams and returns 503 if one is unavailable. It
has no credential, repository or data mounts. Streamlit
remains attached only to internal `ui`, with no published host port or direct
ingress/egress; its API connection remains on `ui`.

The optional [Avalonia overlay](../../deploy/docker/compose.avalonia.yaml)
adds the desktop and an internal `desktop-backplane`, shared by the desktop and
existing gateway. The gateway routes `/avalonia/` to `desktop-display:6080`;
the desktop calls the API over `ui`. The overlay adds no published port and
uses separate desktop credentials and a combined API verifier.

The `ui` network connects Streamlit, the gateway, API and optional desktop.
The API is also attached to the separate `backend` network, which connects it
to Ollama and is not declared `internal`. Neither the API nor Ollama
publishes a host port in the base Compose file. The Podman override contains volume and initializer
settings; it does not add or replace the gateway. This topology addresses the
fact that Docker Desktop/Docker Engine does not actually publish the Streamlit
host port when that service is attached only to an internal network. Docker
Engine 28.0.0 or newer remains required for loopback-only host publication.
Live Windows Podman deployment is verified; Docker Desktop/Docker Engine
runtime validation remains unavailable on this host.

For local Windows VS Code use only, the separate
[Compose opt-in](../../deploy/docker/compose.ollama-local.yaml) adds
`127.0.0.1:11434:11434` to the existing Ollama service. It is not part of the
base topology or startup helper defaults. It preserves the service's model
volume and API's private Compose-network connection to Ollama. It does not
change MCP's `network_mode: none`; MCP remains disconnected from Ollama. Recreating
Ollama to add or remove the mapping may interrupt in-flight requests. See the
[VS Code Ollama guide](../how-to-guide/vscode-ollama.md). Docker Engine must
be version 28.0.0 or newer: older releases can permit same-layer-2 access to
ports published on loopback. Podman behavior is separate and must be checked
on the Windows host.

## Streamlit image

The UI image is defined by
[deploy/docker/streamlit/Dockerfile](../../deploy/docker/streamlit/Dockerfile).
It is based on `python:3.11.11-slim-bookworm` and installs:

- Git.
- HTTP and Streamlit dependencies from `requirements-streamlit.txt`.
- API authentication and HTTP client helpers only.
- The `apps/streamlit/src/rag_ui` presentation package.
- Streamlit configuration.

The container sets `PYTHONPATH=/app/packages/python/src:/app/apps/streamlit/src`,
uses `HOME=/tmp/app` for Streamlit's ephemeral runtime state on the writable
tmpfs, disables Python bytecode writes and starts:

```text
streamlit run apps/streamlit/src/rag_ui/app.py
```

The image does not execute repository code. It also does not download the
configured embedding or Ollama models while building; model setup happens at
runtime or through explicit model operations.

The container mounts only the restricted Streamlit API token and runs as UID/GID
1000 in the application image. It does not mount the repository, published
indexes or embedding cache and does not perform RAG operations itself.

## API image

The API image is defined by
[deploy/docker/api/Dockerfile](../../deploy/docker/api/Dockerfile). It installs
the shared core requirements plus `requirements-api.txt`, copies
`rag_repo.core` and `rag_repo.api`, and starts Uvicorn on the private Compose
networks (`ui` and `backend`).
The API mounts the repository read-only, the index and embedding-cache
volumes read-write, and the API verifier file read-only. It handles UI-side
RAG orchestration, index writes and Ollama requests. The optional MCP service
also reads the repository and published index/cache, but only through its
separate read-only adapter.

## MCP image

The optional MCP service uses the separate
[deploy/docker/mcp/Dockerfile](../../deploy/docker/mcp/Dockerfile) and
`requirements-mcp.txt`. The Streamlit image installs only
`requirements-streamlit.txt`. The MCP image copies only `packages/python/src/rag_repo/core` and
`packages/python/src/rag_repo/mcp`; it does not install Streamlit or Mermaid assets.

The MCP image starts `python -m rag_repo.mcp.server` over stdio. Its Compose
service uses the same configured read-only repository, published index and
embedding-cache volumes, but has its own image. It has no Ollama dependency,
network connection or published port. A managed-Git Podman startup and MCP
discovery smoke test passed; read-only cache loading and broader provider/client
lifecycle remain unverified. See
[MCP deployment status](../deployment.md#mcp-retrieval).

## Base Compose services

### `streamlit`

The `streamlit` service builds the Streamlit image and sets:

- `RAG_API_URL=http://api:8000`
- `RAG_API_TOKEN_FILE=/run/secrets/streamlit_api_token`

It mounts only the restricted Streamlit token file. The browser reaches this
service through the loopback-published gateway; Streamlit sends API requests
server-to-server. The app itself has no published host port and remains
attached only to the internal `ui` network.

The app depends on the API health check and never waits for or contacts Ollama
directly. Raw Compose commands do not pull models; the API checks configured
model availability before allowing model-load or answer jobs. The startup
helper may explicitly check and pull configured models for managed convenience,
but that behavior is separate from normal app startup and does not happen in
the isolated runtime baseline.

### `api`

The `api` service builds the separate backend image and sets `REPOSITORY_ROOT`,
`INDEX_DIR`, `HF_HOME`, `OLLAMA_URL`, model settings and the token-verifier
path. It mounts the configured repository at `/repository` read-only, `index-data`
at `/data`, `embedding-models` at `/models`, and the verifier file read-only.
The repository bind source comes from `REPOSITORY_PATH`; Compose creates no host
directory when the path is missing because `create_host_path` is disabled.
The API listens on port `8000` only on Compose networks and depends on the
Ollama service. It is attached to both `ui` and `backend` so Streamlit can call
it while it can reach Ollama.

### `mermaidx-renderer`

The non-root, network-isolated renderer shares only the `mermaid-socket`
volume with the API, which mounts it read-only. A separate restricted
initializer provisions the socket directory. The checked-in Unix-only seccomp
profile and resource limits are required; see the
[deployment guide](../deployment.md#mermaid-renderer) for runtime evidence,
startup behavior and recovery limits.

### `ollama`

The `ollama` service uses `ollama/ollama:0.40.25` and stores downloaded models in
the `ollama-models` named volume at `/root/.ollama`. The API receives
`OLLAMA_MODEL` and the optional comma-separated `OLLAMA_MODELS` list. The
Ollama service receives `OLLAMA_MODEL` plus the additional-model list under
`REPO_RAG_OLLAMA_MODELS` for the startup helper's model checks.
The internal name avoids overriding Ollama's own `OLLAMA_MODELS` model-directory
setting, so models remain in the persistent volume.

The service is reachable from the API through the Compose hostname `ollama`.
The Streamlit app does not receive an Ollama URL or dependency. Ollama is not
host-published in the base configuration.

## Named volumes

| Volume | Container location | Purpose |
|---|---|---|
| `index-data` | `/data` | FAISS generations and index metadata |
| `embedding-models` | `/models` | Hugging Face cache |
| `ollama-models` | `/root/.ollama` | Downloaded Ollama models |
| `chat-history` | `/data/chat-history` | Explicitly saved Streamlit conversations |
| `mermaid-socket` | `/run/mermaid` | Private renderer socket |

The volumes persist across `docker compose down` and container restarts.
`docker compose down --volumes` deletes all volumes declared by the project,
including saved chat history, index and model data.

These volumes and the local index can contain repository source text, saved
chat questions, answers and cited excerpts, or model downloads. Treat them as
sensitive and restrict access to the Docker host.

Before API startup, `volume-init` checks `/data` and `/models`. If a directory
is empty, it may set only the top-level directory ownership to UID/GID 1000;
if it contains data, it does not recursively change ownership or permissions.
Both cases must pass a non-mutating permission inspection under UID/GID 1000.
Index files must be readable and writable with no symlinks. The model cache
allows readable, read-only files and file links to readable regular files
within that cache; it rejects directory links and links outside the cache.
Failure or an inspection timeout
blocks startup and requires an explicit operator-controlled migration or a
fresh volume. The initializer receives only CHOWN, DAC_OVERRIDE, FOWNER,
SETUID and SETGID: FOWNER permits setting private modes on mounted credential
directories, while SETUID/SETGID drops identity for the data inspection. The
API/app capabilities remain dropped.
The initializer generates the token and verifier inside separate persistent
credential volumes, owned by UID/GID 1000 with private directory and file
permissions. The API and Streamlit mount their respective volumes read-only.
With the optional Avalonia overlay, the network-isolated
`avalonia-credentials-init` reads those base credential volumes and prepares
`desktop-secrets` for the desktop token and `avalonia-api-secrets` for the
combined API verifier. The desktop and API mount these overlay volumes
read-only; the API is configured to use the combined verifier.
Existing inconsistent or insecure pairs block startup without replacement.
No host secret bind or image-embedded credentials are used. Host-source
credential validation remains fail-closed for direct provisioning paths.
See the [deployment guide](../deployment.md#api-credential-provisioning) for
recovery and rotation limitations.
Docker/Podman upgrades from existing root-owned volumes require an explicit,
data-preserving migration and are not performed automatically.

## Managed repository mode

[deploy/docker/compose.git.yaml](../../deploy/docker/compose.git.yaml)
adds a separate `repository-sync` service and replaces the host bind mount with
the `repository-data` named volume.

The override changes the app to:

- `REPOSITORY_LABEL=<REPOSITORY_URL>`
- `REPOSITORY_URL=<REPOSITORY_URL>`
- `REPOSITORY_URLS=<REPOSITORY_URLS>` when list mode is configured
- `INDEX_DIR=/data/git-index`

This keeps the local-mount index separate from the managed-clone index.

The sync service:

- Uses the dedicated
  [deploy/docker/repository-sync/Dockerfile](../../deploy/docker/repository-sync/Dockerfile).
- Runs `python -m rag_repo.core.repository`.
- Targets `/repository`.
- Writes the `repository-data` volume.
- Runs only when explicitly invoked or by its profile.
- Uses a separate `repository-fetch` network.
- Runs with a read-only root filesystem.
- Drops Linux capabilities and disables privilege escalation.

The app mount remains read-only. A managed clone is not fetched or updated
during app startup or while answering a question.

## Hybrid repository mode

[deploy/docker/compose.hybrid.yaml](../../deploy/docker/compose.hybrid.yaml)
is applied after the managed-Git overlay. It mounts the configured
`REPOSITORY_PATH` at `/local-repository` and the managed `repository-data`
volume at `/managed-repositories`, both read-only, then gives the API and
optional MCP service both roots. The sync service continues to write only the
managed volume at `/repository`. Hybrid mode uses `/data/git-index` so each
repository has its own persistent index; it does not sync or modify the local
checkout. Discovery requires at least one managed URL, and repository labels
identify each source as `Local -` or `Managed -`.

## GPU overrides

### Docker Desktop or Docker Engine

[deploy/docker/compose.gpu.yaml](../../deploy/docker/compose.gpu.yaml)
adds an NVIDIA device reservation to the Ollama service:

```yaml
count: all
capabilities: [gpu]
```

This affects Ollama model inference only. The embedding model continues to run
on CPU in the application container.

An unavailable NVIDIA runtime or device causes container creation to fail;
Compose does not silently fall back to CPU. For CPU operation, omit this
override.

### Podman

[deploy/podman/compose.podman-gpu.yaml](../../deploy/podman/compose.podman-gpu.yaml)
requests `nvidia.com/gpu=all` through CDI. It is intended for the Podman setup
and must not be combined with the Docker NVIDIA override.

## Network and security boundaries

- The gateway is the only UI service with a loopback-published host
  port; Streamlit itself has no published port and remains on internal `ui`.
- The read-only, non-root gateway joins `ui` and `ui-ingress`, serves `/`,
  forwards `/streamlit/` to `streamlit:8501`, and has no credential,
  repository or data mounts. The optional overlay also joins it to internal
  `desktop-backplane` for `/avalonia/` traffic to `desktop-display:6080`.
- `ui-ingress` is not internal, so a compromised gateway can egress despite
  having no mounted credentials or repository/data.
- The gateway returns HTTP 403 unless the `Host` header is `localhost` or
  `127.0.0.1` with the configured `APP_PORT`; custom hostnames are rejected.
  WebSocket upgrades also require a matching HTTP Origin. Streamlit remains
  responsible for its own Origin protection.
- Streamlit has no direct ingress/egress beyond the internal UI network; it
  reaches the API there, while the gateway supplies browser ingress.
- Streamlit calls the API on internal `ui`; the API reaches Ollama on private
  `backend`.
- Ollama has no host-published port by default. An optional override publishes
  only `127.0.0.1:11434`; it must not use a wildcard or LAN address.
  Docker Engine 28.0.0 or newer is required for Docker's documented
  same-host-only loopback behavior.
- The repository bind mount is read-only.
- Managed repository writes are restricted to the explicit sync service.
- Sync does not accept private repositories or credentials.
- Sync disables credential prompts and Git hooks.
- MCP uses `network_mode: none` and has no access to Ollama.
- Repository source is untrusted, but the app does not execute it.
- The UI is unauthenticated and must not be exposed to an untrusted network.

Exclusions, mount protections and validation reduce risk but do not form a
complete secret or code-security boundary.

## Persistence and recovery

Use one consistent Compose configuration for subsequent `up`, `stop`, `exec`,
and `down` operations.

Typical local/CPU startup:

```powershell
docker compose --env-file .env -f deploy\docker\compose.yaml up -d --build
# Replace this with OLLAMA_MODEL from .env for direct Compose use.
docker compose --env-file .env -f deploy\docker\compose.yaml exec ollama ollama pull mimo-v2.6:9b-q4_K_M
```

The startup helper starts Ollama, waits up to 30 seconds for its API, checks
`OLLAMA_MODEL` and optional comma-separated `OLLAMA_MODELS`, and pulls missing
models before starting the app. Pull progress and errors are shown in the
terminal. `OLLAMA_MODEL` defaults to `mimo-v2.6:9b-q4_K_M`; `OLLAMA_MODELS` is an
optional comma-separated list of additional models to ensure. The application
lists only models configured through `OLLAMA_MODEL` and `OLLAMA_MODELS`, and
checks those names against installed Ollama models; direct Compose startup does
not pull models.

Additional files are stacked after the base Compose file for Git or GPU mode:

```text
compose.yaml
+ compose.git.yaml
+ compose.gpu.yaml
```

Use the same combination for later commands. Managed-clone updates should stop
the app, run the sync service, restart the app and rebuild the index explicitly.
