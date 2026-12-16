# Docker Infrastructure

The application runs through Docker Compose from
[deploy/docker/compose.yaml](../../deploy/docker/compose.yaml).
The default configuration provides the Streamlit application and an Ollama
model server on a private Compose network.

## Base topology

![Docker Compose architecture showing browser and VS Code consumers, separate Streamlit and optional MCP images, read-only MCP mounts and opt-in loopback access to Ollama](../diagrams/docker-compose.svg)

The services communicate over the Compose network; it is not configured as an
`internal: true` network. Ollama is not published to the host. The application
publishes only port `8501` on `127.0.0.1`; an optional `APP_PORT` changes the
host port.

For local Windows VS Code use only, the separate
[Compose opt-in](../../deploy/docker/compose.ollama-local.yaml) adds
`127.0.0.1:11434:11434` to the existing Ollama service. It is not part of the
base topology or startup helper defaults. It preserves the service's model
volume and private Compose-network connection from the app. It does not change
MCP's `network_mode: none`; MCP remains disconnected from Ollama. Recreating
Ollama to add or remove the mapping may interrupt in-flight requests. See the
[VS Code Ollama guide](../how-to-guide/vscode-ollama.md). Docker Engine must
be version 28.0.0 or newer: older releases can permit same-layer-2 access to
ports published on loopback. Podman behavior is separate and must be checked
on the Windows host.

## Application image

The application image is defined by
[deploy/docker/Dockerfile](../../deploy/docker/Dockerfile).
It is based on `python:3.11.11-slim-bookworm` and installs:

- Git.
- Python dependencies from `requirements.txt`.
- CPU Torch wheels from the PyTorch CPU index.
- The pinned Mermaid browser renderer, built in a separate Node stage and served
  only from the app's local static directory.
- The `src/repo_rag` package.
- Streamlit configuration.

The container sets `PYTHONPATH=/app/src`, disables Python bytecode writes and
starts:

```text
streamlit run src/repo_rag/app.py
```

The image does not execute repository code. It also does not download the
configured embedding or Ollama models while building; model setup happens at
runtime or through explicit model operations.

## MCP image

The optional MCP service uses the separate
[deploy/docker/Dockerfile.mcp](../../deploy/docker/Dockerfile.mcp) and
`requirements-mcp.txt`. The Streamlit image installs
`requirements-streamlit.txt`; both files include the same pinned
`requirements-core.txt`. The MCP image copies only `src/repo_core` and
`src/repo_mcp`; it does not install Streamlit or Mermaid assets. The Streamlit
image copies `src/repo_core` and `src/repo_rag`.

The MCP image starts `python -m repo_mcp.server` over stdio. Its Compose
service uses the same configured read-only repository, published index and
embedding-cache volumes, but has its own image. It has no Ollama dependency,
network connection or published port. A managed-Git Podman startup and MCP
discovery smoke test passed; read-only cache loading and broader provider/client
lifecycle remain unverified. See
[MCP deployment status](../deployment.md#mcp-retrieval).

## Base Compose services

### `app`

The `app` service builds the application image and sets:

- `REPOSITORY_ROOT=/repository`
- `INDEX_DIR=/data/index`
- `HF_HOME=/models/huggingface`
- `OLLAMA_URL=http://ollama:11434`
- `EMBEDDING_MODEL`
- `EMBEDDING_CPU_TUNE`
- `EMBEDDING_REUSE`
- `OLLAMA_MODEL`

It mounts:

- The configured repository at `/repository` as read-only.
- `index-data` at `/data`.
- `embedding-models` at `/models`.

The bind mount source comes from `REPOSITORY_PATH`. Compose creates no host
directory when that path is missing because `create_host_path` is disabled.

The app waits for the Ollama container to start, but this does not prove that
the requested model exists. The startup helper separately waits for Ollama's
API and ensures `OLLAMA_MODEL` and any `OLLAMA_MODELS` entries are available
before its final app-start command. Raw Compose commands do not pull models;
the UI checks model availability before allowing questions.

### `ollama`

The `ollama` service uses `ollama/ollama:0.40.21` and stores downloaded models in
the `ollama-models` named volume at `/root/.ollama`. Compose passes
`OLLAMA_MODEL` and the optional comma-separated `OLLAMA_MODELS` list to the app,
and passes the additional-model list to the service as
`REPO_RAG_OLLAMA_MODELS` for the startup helper's model checks.
The internal name avoids overriding Ollama's own `OLLAMA_MODELS` model-directory
setting, so models remain in the persistent volume.

The service is reachable from `app` through the Compose hostname `ollama`.
It is not host-published in the base configuration.

## Named volumes

| Volume | Container location | Purpose |
|---|---|---|
| `index-data` | `/data` | FAISS generations and index metadata |
| `embedding-models` | `/models` | Hugging Face cache |
| `ollama-models` | `/root/.ollama` | Downloaded Ollama models |

The volumes persist across `docker compose down` and container restarts.
`docker compose down --volumes` deletes all volumes declared by the project,
including index and model data.

These volumes and the local index can contain repository source text or model
downloads. Treat them as sensitive and restrict access to the Docker host.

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

- Uses the same application image.
- Runs `python -m repo_core.repository`.
- Targets `/repository`.
- Writes the `repository-data` volume.
- Runs only when explicitly invoked or by its profile.
- Uses a separate `repository-fetch` network.
- Runs with a read-only root filesystem.
- Drops Linux capabilities and disables privilege escalation.

The app mount remains read-only. A managed clone is not fetched or updated
during app startup or while answering a question.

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

[deploy/docker/compose.podman-gpu.yaml](../../deploy/docker/compose.podman-gpu.yaml)
requests `nvidia.com/gpu=all` through CDI. It is intended for the Podman setup
and must not be combined with the Docker NVIDIA override.

## Network and security boundaries

- The application UI uses loopback host binding.
- The application and Ollama communicate on the private Compose network.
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
docker compose --env-file .env -f deploy\docker\compose.yaml exec ollama ollama pull mimo-v2.6:9b
```

The startup helper starts Ollama, waits up to 30 seconds for its API, checks
`OLLAMA_MODEL` and optional comma-separated `OLLAMA_MODELS`, and pulls missing
models before starting the app. Pull progress and errors are shown in the
terminal. `OLLAMA_MODEL` defaults to `mimo-v2.6:9b`; `OLLAMA_MODELS` is an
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
