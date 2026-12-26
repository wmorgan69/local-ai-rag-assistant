# VS Code Ollama Integration Specification

**First recorded in Git:** 2026-12-16

**Implementation:** Already recorded as implemented by 2026-12-16 for the
tested configuration; see verification boundaries below.

## Status

The repository implementation includes the opt-in startup-helper flag, the
loopback-only Compose override, and the user guide. Static checks and the
approved Windows/Podman networking validation pass. A local VS Code chat with
the official Ollama extension and `mimo-v2.6:9b` also returned an HTML example.
These checks do not validate file-reading tools or other hosts and clients.

- `bash -n deploy/docker-dev-start.sh`
- `bash tests/deployment/docker-dev-start.test.sh`
- `python tests/deployment/check_ollama_local_compose.py`

The live check used the existing `repo-rag` project with
`--env-file .env`, its original `compose.yaml`, `compose.git.yaml`, and
`compose.podman-gpu.yaml` files, adding only `compose.ollama-local.yaml`.
Initial Ollama container `6831c469422f` and app container `1b326c2b8087` were
rechecked; before recreation, Windows had no listener on port 11434. After
opting in and running `up -d --no-deps ollama`:

- The only Windows listener was `127.0.0.1:11434`; host `GET /api/tags`
  succeeded.
- All eight model names and digests matched before and after, and the
  `repo-rag_ollama-models` volume was preserved.
- The app container ID remained `1b326c2b8087`; its private
  `http://ollama:11434/api/tags` request succeeded and Streamlit health
  returned HTTP 200 `ok`.
- Rollback with the original Compose files (without the opt-in override)
  removed the Windows listener and caused the host API request to fail.
  Re-enabling the override and repeating the checks passed.

At the end of that networking check, the Ollama container ID was
`78bf9ed8bfa2` and the app remained `1b326c2b8087`. No inference or extension
installation was performed during that check. A subsequent local VS Code
recording shows the official extension, local model selection and a synthetic
chat response. The recording does not establish a file-reading tool call or
independently verify the Compose service identity at capture time.

## Goal

Allow a local VS Code client to use an installed model served by the project's
Ollama service, while keeping host access private by default and preserving
the app's existing RAG workflow, repository mounts, indexes and model volumes.

![Local VS Code access to the project Ollama service](../diagrams/integrations/vscode-ollama-integration.svg)

## Requirements

### Host access and startup

- The base Compose configuration must not publish Ollama's API to the host.
  The API continues to use its private
  `OLLAMA_URL=http://ollama:11434` connection.
- Host access is an explicit opt-in. The
  [loopback Compose override](../../deploy/docker/compose.ollama-local.yaml)
  publishes only `127.0.0.1:11434:11434`. Never bind to a wildcard, LAN
  address, or change the container's internal listener to loopback.
- For the standard project, `deploy/docker-dev-start.sh --host-ollama` applies
  the override, validates the merged Compose configuration, and then follows
  the helper's normal startup and configured-model checks. It may pull
  configured models that are missing. The option cannot be combined with
  `--setup-gpu`.
- When the helper uses Docker, the Docker Engine server must be version
  28.0.0 or newer. This is required for Docker's loopback-only publishing
  guarantee. Podman is a separate implementation; no equivalent version
  guarantee is specified, so verify its actual host listener and forwarding.
- The advanced direct-Compose path supports custom project names, extra
  overrides, alternate host ports, and users who do not want the helper's
  normal model-download behavior. Preserve the existing project, `.env`,
  repository mode, GPU selection and override order.
- If the default port is occupied, identify the listener without stopping it.
  An alternate port must still bind to `127.0.0.1` and map to container port
  `11434`.
- Changing the port mapping requires approval and recreating only Ollama.
  Preserve the existing volumes and do not use `down --volumes`, rebuild
  indexes, sync repositories, or change the app's selected answer model.

### Supported client and network context

- The guide covers local VS Code sessions on Windows, macOS and Linux. The
  Windows startup helper can be run from Bash, including Git Bash; WSL is not
  a prerequisite. Direct Windows Compose instructions use PowerShell, while
  macOS/Linux instructions use Bash or Zsh.
- WSL, Dev Containers and remote VS Code sessions are different network
  locations and are not covered by the local-host procedure. If the Compose
  engine runs in a VM or on another host, verify that its published port is
  forwarded to the machine running VS Code. `127.0.0.1` in the client always
  refers to the VS Code host.
- A loopback-bound Ollama API has no authentication and remains accessible to
  other local processes. Do not describe this as public, LAN-accessible, or
  fully isolated from the host.

### VS Code provider behavior

- Use the official Ollama extension or another explicitly configured
  compatible provider. Confirm the current VS Code, extension and provider
  requirements before installation or configuration; installation and user
  settings require the user's approval.
- The Ollama extension uses `http://127.0.0.1:11434` by default. Configure a
  different endpoint only when the verified host port differs. An
  OpenAI-compatible provider may require the `/v1` API prefix; do not confuse
  that URL with the Ollama extension's endpoint.
- Refresh the provider's model list and explicitly select an installed
  compatible model. Do not silently fall back to Auto, Fusion or a cloud
  provider. Copilot agent-host BYOK availability and settings, including
  `chat.agentHost.byokModels.enabled`, depend on the installed VS Code
  version; the native local Ollama extension does not require BYOK solely to
  use a local model.
- Test first with a synthetic prompt and, if available, a harmless read-only
  tool in an empty scratch workspace. Do not use repository content or
  write-capable tools for the initial check. A model's advertised tool support
  or context limit does not prove client compatibility, actual tool routing,
  allocated context or adequate host memory.

### RAG and MCP boundaries

- VS Code's Ollama provider performs local model inference; it does not search
  the repository index. The app's Streamlit workflow remains responsible for
  indexed retrieval and its configured answer model.
- MCP remains read-only for indexed excerpts and must not gain network access
  to Ollama. A VS Code client may separately combine model inference and MCP
  retrieval; that is a distinct workflow and may send excerpts to a cloud
  model depending on the selected provider.
- Local inference does not make every extension, account feature, telemetry
  path or VS Code operation offline or local-only.

### Rollback

- Stop using the Ollama provider, remove only the optional host-publishing
  override, and recreate only Ollama with approval.
- Preserve model, app and index volumes. Verify the Compose project no longer
  publishes a host port and check the target host's listener; do not stop an
  unrelated process that still owns the port.
- Rollback must not uninstall VS Code extensions, delete models or indexes,
  stop the app, or use `down --volumes`.

## Verification boundaries

Static Compose and helper checks establish configuration behavior only. Live
Windows listener, API, app connectivity, volume preservation, rollback and
re-enable were verified for the target Podman setup above. This does not
establish forwarding behavior for Docker Desktop or other hosts. VS Code
provider/client and model behavior still require separate validation.

Remaining client validation should record the selected provider and model,
synthetic chat result, read-only tool-call result if available, errors,
observed context and resource behavior. Do not infer success from a model
capability declaration or silently switch providers after a failure.

## Acceptance criteria

- Without the opt-in override, Ollama remains private to the Compose network.
- With the override, only an IPv4 loopback host port is configured; Docker
  requires Engine 28.0.0 or newer, and Podman/VM forwarding is verified on the
  target host.
- The existing app-to-Ollama connection, model volumes, repository mounts,
  indexes, configured answer model and MCP network isolation are preserved.
- The VS Code client uses an explicitly selected installed Ollama model and
  reports errors rather than silently falling back. Any claims about live
  chat, tool calls or rollback are supported by target-host evidence.
- The [user guide](../how-to-guide/vscode-ollama.md) covers setup, verification,
  platform differences, troubleshooting, limitations and volume-preserving
  rollback.

## References

- [VS Code model providers and local models](https://code.visualstudio.com/docs/agent-customization/model-providers)
- [VS Code language-model selection](https://code.visualstudio.com/docs/agent-customization/language-models)
- [Container installation and Podman guidance](../../deploy/readme-docker.md)
- [Docker port publishing and localhost security](https://docs.docker.com/engine/network/port-publishing/)
