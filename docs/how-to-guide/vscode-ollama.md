# Use the project's Ollama model from VS Code

This opt-in guide covers local Windows, macOS, and Linux VS Code sessions
connecting to the project's existing Ollama service. Ollama is not published
to the host by default. Enabling this Compose override publishes its API on
IPv4 loopback only; it does not add Ollama access to MCP, install an extension,
or change the app's selected answer model.

The Compose configuration and live Windows/Podman networking checks passed for
the target project (details below). A local VS Code chat using the official
Ollama extension and `mimo-v2.6:9b` returned an HTML example. Other hosts,
file-reading tools, actual allocated context and general chat quality remain
unverified.

## Live validation status — 2026-12-15

The approved Windows/Podman check used the existing `repo-rag` project and its
original Compose files (`compose.yaml`, `compose.git.yaml`, and
`compose.podman-gpu.yaml`), adding only `compose.ollama-local.yaml`. Windows
reported only the `127.0.0.1:11434` listener and the host `/api/tags` request
succeeded. All eight installed model names and digests matched before and
after; the `repo-rag_ollama-models` volume remained in use. The app retained
its container and successfully reached `http://ollama:11434/api/tags`; its
Streamlit health endpoint returned HTTP 200 with `ok`.

Rollback with the original Compose files, excluding the opt-in override,
removed the Windows listener and made the host API request fail. Re-enabling
the override and repeating the checks passed. No inference, model download,
extension installation or VS Code user-setting change was performed during
that networking check.

On 2026-12-16, a separate local VS Code recording showed installation of the
official extension, selection of `mimo-v2.6:9b` and an HTML chat response. It
did not demonstrate a file-reading tool or independently verify the Compose
service identity at capture time. [Watch the demo](../videos/demo.html).

![Local VS Code access to the project Ollama service](../diagrams/integrations/vscode-ollama-integration.svg)

[Open the diagram separately to zoom](../diagrams/integrations/vscode-ollama-integration.svg).

## Contents

- [Before you start](#before-you-start)
- [Recommended: development startup helper](#recommended-development-startup-helper)
- [Direct Compose path (advanced)](#direct-compose-path-advanced)
  - [Inspect your current setup](#inspect-your-current-setup-without-exposing-configuration)
  - [Opt in to the loopback port](#opt-in-to-the-loopback-port)
  - [If port 11434 is occupied](#if-port-11434-is-occupied)
  - [Verify the host listener and API](#verify-the-host-listener-and-api-all-platforms)
- [Configure and verify VS Code](#configure-and-verify-vs-code)
- [Keep inference separate from RAG and MCP](#keep-inference-separate-from-rag-and-mcp)
- [Troubleshooting](#troubleshooting)
- [Roll back host access](#roll-back-host-access)

## Before you start

- Use a **local** VS Code session and follow the Windows or macOS/Linux
  instructions below. WSL, Dev Containers and remote VS Code sessions are
  different network locations; do not broaden the listener to accommodate them.
- Run Compose against the engine that owns this project. If that engine runs
  in a VM or on another host, confirm separately that its published port is
  forwarded to the machine running VS Code; `127.0.0.1` in the client always
  refers to the VS Code host.
- Keep the existing engine, Podman connection or Docker context, Compose
  project name, `.env` selection and all current Compose overrides. The
  examples use `repo-rag`; replace it with your existing project name.
- The development helper starts the project Ollama service and pulls any
  configured models that are missing. If you do not want model downloads,
  ensure your chosen model is already installed and use the direct Compose
  path below.
- Check the installed VS Code version and provider documentation. The verified
  Marketplace listing is the official `Ollama.ollama` extension, version
  0.0.14, requiring VS Code 1.127 or newer. These listing details can change;
  confirm them before installation. Local models do not require a sign-in.
  Extension installation is optional and requires your approval.
- Ensure enough RAM/VRAM for Ollama and other workloads. An advertised maximum
  context is not the context actually allocated by the model/provider; larger
  contexts consume more memory.
- If port 11434 is already in use, do not stop another process to claim it.
  Compose will report a bind conflict; use the troubleshooting guidance to
  identify the listener.
- **Docker Engine:** use version 28.0.0 or newer, including the Engine bundled
  with Docker Desktop. Docker documents that on older Engine releases,
  same-layer-2 hosts may reach ports published to localhost despite the
  `127.0.0.1` binding. The Docker warning does not establish a Podman version
  guarantee; verify the actual host listener for the selected provider.

## Recommended: development startup helper

For the standard `repo-rag` project, use the
[development startup helper](../../deploy/docker-dev-start.sh) with
`--host-ollama` and the same options you normally use:

```bash
bash deploy/docker-dev-start.sh --host-ollama
bash deploy/docker-dev-start.sh --podman --git --gpu --host-ollama
```

The helper checks the engine and `.env`, validates the merged Compose
configuration, and enforces Docker Engine 28.0.0 or newer. It then performs its
normal startup and model checks, pulling configured models that are missing.
The host API is published only on `127.0.0.1:11434`; without the flag it stays
private. This option cannot be combined with `--setup-gpu`.

If Compose reports a port conflict, identify the existing listener without
stopping it. Use [Verify the host listener and API (all platforms)](#verify-the-host-listener-and-api-all-platforms)
to check the port before startup and verify the actual binding afterward,
especially with Podman or a VM-backed engine. Use the direct Compose path below
if you use a different project name or extra overrides, need an alternate
port, or do not want the helper's normal model-download behavior.

## Direct Compose path (advanced)

Use this path when you need to preserve a custom Compose setup or choose an
alternate host port. It also lets you inspect the current project and model
state without starting services. Keep commands for each platform in the same
shell session; later steps reuse the variables initialized here.

### Inspect your current setup without exposing configuration

From the repository root, initialize the Compose arguments for your shell.
These examples use Podman, managed Git, and its NVIDIA GPU override:

**Windows (PowerShell):**
```powershell
$engine = 'podman'
$compose = @(
  '--env-file', '.env',
  '-p', 'repo-rag',
  '-f', 'deploy\docker\compose.yaml',
  '-f', 'deploy\docker\compose.git.yaml',
  '-f', 'deploy\podman\compose.podman-gpu.yaml'
)
$baseCompose = $compose
```

**macOS/Linux (Bash or Zsh):**

```bash
engine=podman
compose_args=(
  --env-file .env
  -p repo-rag
  -f deploy/docker/compose.yaml
  -f deploy/docker/compose.git.yaml
  -f deploy/podman/compose.podman-gpu.yaml
)
base_compose_args=("${compose_args[@]}")
```

Use the engine, project name, `.env`, Git mode, GPU override, and override
order from your existing setup. For a local repository, omit
`compose.git.yaml`. For CPU mode, omit the GPU override. For Docker NVIDIA,
use `compose.gpu.yaml` instead of `compose.podman-gpu.yaml`; never combine the
two GPU overrides. The Git override requires Compose 2.24.4 or newer. Do not
switch engines or Podman connections to follow these examples.

Check the engine and rendered configuration without printing the resolved
configuration or `.env` values:

**Windows (PowerShell):**

```powershell
& $engine version
& $engine compose version
& $engine compose @compose config --quiet
& $engine compose @compose ps -a --format 'table {{.Name}}\t{{.Service}}\t{{.State}}\t{{.Ports}}'
```

**macOS/Linux (Bash or Zsh):**

```bash
"$engine" version
"$engine" compose version
"$engine" compose "${compose_args[@]}" config --quiet
"$engine" compose "${compose_args[@]}" ps -a --format 'table {{.Name}}\t{{.Service}}\t{{.State}}\t{{.Ports}}'
```

For Docker, confirm the **server** version (Docker Desktop's bundled Engine)
meets the minimum above:

**Windows (PowerShell):**

```powershell
if ($engine -eq 'docker') {
  docker info --format '{{.ServerVersion}}'
}
```

**macOS/Linux (Bash or Zsh):**

```bash
if [ "$engine" = docker ]; then
  "$engine" info --format '{{.ServerVersion}}'
fi
```

Do not continue with Docker Engine older than 28.0.0. See Docker's
[port-publishing security notes](https://docs.docker.com/engine/network/port-publishing/).

Before opting in, use the matching listener check in
[Verify the host listener and API](#verify-the-host-listener-and-api-all-platforms)
below. If a listener is already present, identify its owner and do not terminate it.

Confirm that the intended model is already installed without changing model
state:

**Windows (PowerShell):**

```powershell
& $engine compose @compose exec ollama ollama list
```

**macOS/Linux (Bash or Zsh):**

```bash
"$engine" compose "${compose_args[@]}" exec ollama ollama list
```

Model names are shown by this command; do not share output that could reveal
private local setup. The procedure does not read or print `.env`.

### Opt in to the loopback port

Append the project override **after** the same base, managed-Git and GPU
overrides you selected above:

**Windows (PowerShell):**

```powershell
$compose += @('-f', 'deploy\docker\compose.ollama-local.yaml')
& $engine compose @compose config --quiet
```

**macOS/Linux (Bash or Zsh):**

```bash
compose_args+=(-f deploy/docker/compose.ollama-local.yaml)
"$engine" compose "${compose_args[@]}" config --quiet
```

This file adds only `127.0.0.1:11434:11434` to the existing Ollama service.
For Docker, the loopback-only guarantee requires Engine 28.0.0 or newer;
older Engine versions can allow same-layer-2 access. Podman is a separate
implementation, so verify its actual host listener rather than assuming
identical forwarding behavior. The override preserves the Ollama model
volume, app/index volumes, repository mode, GPU selection, the API's internal
`OLLAMA_URL=http://ollama:11434`, and MCP's `network_mode: none`. The base
Compose file remains private-by-default.

Changing the port mapping requires recreating the Ollama container and
interrupts any in-flight app or VS Code requests. **Get approval before running
the next command.** It recreates only this service, does not build an image or
remove volumes, and leaves the rest of the Compose project running:

**Windows (PowerShell):**

```powershell
& $engine compose @compose up -d --no-deps --force-recreate ollama
```

**macOS/Linux (Bash or Zsh):**

```bash
"$engine" compose "${compose_args[@]}" up -d --no-deps --force-recreate ollama
```

Do not run `down --volumes`, switch projects/engines, rebuild indexes, resync a
managed repository, or load/pull a model for this change.

### If port 11434 is occupied

Do not edit the tracked default override or stop the existing listener. Choose
an available host port, for example 11435, and check it with the matching
listener command in [Verify the host listener and API](#verify-the-host-listener-and-api-all-platforms)
below. If it is free, create a small temporary override outside the repository:

**Windows (PowerShell):**

```powershell
$ollamaHostPort = 11435

$customOverride = Join-Path $env:TEMP 'compose.ollama-local-port.yaml'
if (Test-Path $customOverride) {
  throw "Temporary override already exists; inspect it before choosing another filename."
}
@"
services:
  ollama:
    ports:
      - "127.0.0.1:${ollamaHostPort}:11434"
"@ | Set-Content -Path $customOverride -Encoding utf8
$compose = $baseCompose
$compose += @('-f', $customOverride)
& $engine compose @compose config --quiet
```

**macOS/Linux (Bash or Zsh):**

```bash
ollama_host_port=11435
custom_override="${TMPDIR:-/tmp}/compose.ollama-local-port-${ollama_host_port}.yaml"
if [ -e "$custom_override" ]; then
  printf 'Temporary override already exists; inspect it before choosing another filename.\n' >&2
  exit 1
fi
cat > "$custom_override" <<EOF
services:
  ollama:
    ports:
      - "127.0.0.1:${ollama_host_port}:11434"
EOF
compose_args=("${base_compose_args[@]}")
compose_args+=(-f "$custom_override")
"$engine" compose "${compose_args[@]}" config --quiet
```

Use the same approval and recreation command above. The VS Code client URL
then uses the selected host port (for example `http://127.0.0.1:11435`). Keep
the container port at 11434 and the host bind address at `127.0.0.1`; never use
a wildcard or LAN address. Keep the temporary file for rollback.

### Verify the host listener and API (all platforms)

Use the matching listener command before opting in and again after startup.
Before opting in, no listener should be reported; if one is, identify its
owner and do not stop it. After startup, confirm that the project listener is
only on `127.0.0.1`. Investigate any wildcard, LAN, or IPv6 wildcard address.
Set the port to your selected host port when using an alternate.

**Windows (PowerShell):**

```powershell
$ollamaHostPort = 11434
$listeners = Get-NetTCPConnection -State Listen -LocalPort $ollamaHostPort -ErrorAction SilentlyContinue
$listeners | Select-Object LocalAddress, LocalPort, OwningProcess
```

**macOS:**

```bash
ollama_host_port=11434
lsof -nP -iTCP:"$ollama_host_port" -sTCP:LISTEN
```

**Linux:**

```bash
ollama_host_port=11434
ss -H -ltnp "sport = :$ollama_host_port"
```

After startup, check API reachability without printing model names:

**Windows (PowerShell):**

```powershell
$ollamaHostPort = 11434  # Use your selected host port, if different.
$tags = Invoke-RestMethod "http://127.0.0.1:$ollamaHostPort/api/tags"
"Ollama API reachable on loopback; installed model count: $($tags.models.Count)"
```

**macOS/Linux (Bash or Zsh):**

```bash
ollama_host_port=11434  # Use your selected host port, if different.
if curl --fail --silent --show-error --output /dev/null \
    "http://127.0.0.1:${ollama_host_port}/api/tags"; then
  printf 'Ollama API is reachable on loopback.\n'
else
  printf 'Ollama API check failed; investigate before continuing.\n' >&2
  exit 1
fi
```

The tags check confirms API reachability but does not load a model or prove
inference, tool calling, model quality, or context allocation.

## Configure and verify VS Code

1. Confirm the VS Code version and that the session is local Windows, macOS,
   or Linux, not WSL, a Dev Container, or remote.
2. Review the [official Ollama extension listing](https://marketplace.visualstudio.com/items?itemName=Ollama.ollama),
   its publisher and permissions, and the [VS Code model-provider guidance](https://code.visualstudio.com/docs/agent-customization/model-providers)
   and [language-model selection guide](https://code.visualstudio.com/docs/agent-customization/language-models)
   for your installed version. If you choose to install it, approve the
   installation yourself. This repository does not install it or edit VS Code
   user settings.
3. The extension discovers Ollama at `http://127.0.0.1:11434` by default.
   Confirm it matches the verified host listener. Only configure an
   endpoint manually for a non-default host port/address or adjust context if
   needed; follow the extension's current instructions and do not copy
   machine-specific settings into this repository.
4. Run **Ollama: Refresh Models** from the Command Palette, then explicitly
   select an installed model under the Ollama provider. If a model is missing,
   use **Ollama: Diagnose Models** to inspect the local provider setup. Do not
   pull a model for these checks.
5. If using the Copilot agent-host BYOK model path instead of the extension's
   local Ollama model UI, check whether your installed version requires
   `chat.agentHost.byokModels.enabled` and enable it only through your own
   VS Code settings if needed. Provider and harness behavior varies by
   version; the native local Ollama extension does not require BYOK solely to
   use a local model.
6. Confirm the selected Ollama provider and installed model in the UI before
   testing. Do not select Auto, Fusion, or an unverified cloud provider as a
   fallback. Adding a provider does not switch an existing conversation.
7. First send a synthetic prompt with no repository text, for example:
   **“Reply with exactly `LOCAL OLLAMA TEST OK`. Do not use tools.”**
   Expected result: that short text appears and the UI identifies the Ollama
   provider and selected local model. Record errors rather than silently
   switching providers.
8. For a tool-call check, open an empty temporary scratch folder as the
   workspace and use a harmless read-only workspace-listing tool, if the
   selected model/client exposes one. Ask it to list names in that folder and
   make no changes. Expected result: the tool call is visibly routed to the
   read-only listing action and returns an empty listing. Do not use a real
   repository, open source files, edit files, run commands, or grant write
   tools for this first check. If no read-only tool is available or the call
   fails, record that; a model's advertised tool support is not proof of
   compatibility.
9. Record the model and provider, observed context allocation if the client
   exposes it, completion/tool-call results, errors and resource behavior.
   Do not increase context beyond available memory. Model-advertised limits
   are not necessarily allocated or usable by the installed extension.

For an alternative OpenAI-compatible provider, its **base URL** may need the
full API prefix `http://127.0.0.1:11434/v1`; the Ollama extension uses the
Ollama base address without `/v1`. Follow the selected provider's current
documentation and do not paste an OpenAI-compatible URL into an Ollama
endpoint field.

## Keep inference separate from RAG and MCP

VS Code's Ollama provider sends prompts to Ollama for local model generation;
it does not search the repository index. The app's Streamlit workflow
retrieves indexed excerpts and sends them to its selected answer model. The
optional MCP server only returns indexed excerpts to an MCP client; MCP has
no network connection to Ollama and cannot generate answers. A VS Code client
may separately combine its selected model with MCP retrieval if configured,
but that is a distinct workflow and excerpts may be sent to a cloud model
depending on the client's selected provider.

Local Ollama inference does not make every extension, account feature,
telemetry path, or VS Code operation offline or local-only. Initial software,
image and model downloads may require network access; this guide does not
download models. A loopback API has no authentication and remains accessible
to other local processes. Sharing Ollama can contend for memory or cause it to
unload a model used by the app. CPU inference may be slow; context length,
concurrent requests, available RAM/VRAM and model size affect performance.

## Troubleshooting

| Symptom | Check |
|---|---|
| Connection refused or API check fails | Confirm the selected project, engine, Compose overrides and Ollama container state. Check the OS-specific listener command above. Inspect logs with `& $engine compose @compose logs --tail 100 ollama` in PowerShell, or `"$engine" compose "${compose_args[@]}" logs --tail 100 ollama` in Bash/Zsh. Do not print `.env`, change engines, or stop unrelated listeners. |
| Port conflict | Use the alternate loopback-port procedure. Do not terminate the listener or bind to a wildcard/LAN address. |
| Model is missing | Check `ollama list` through the same Compose project. This guide does not pull models; obtain approval and use the project's normal model setup separately if needed. |
| Model appears but is not selectable | Verify extension/provider support and the selected local endpoint for the installed VS Code version. Run **Ollama: Refresh Models**; do not assume adding a provider changes an existing conversation. |
| Copilot BYOK model is unavailable | Check the current harness requirements, including `chat.agentHost.byokModels.enabled` where applicable, and confirm the VS Code version supports the provider path. |
| Chat works but tools fail | Check actual model/provider tool-call support and extension version. A model capability declaration alone is insufficient; report the error and do not silently change providers. |
| Context errors, memory pressure or model unloads | Reduce concurrent use or choose a smaller installed model through the normal approved model workflow. Keep context within actual available memory; do not blindly increase limits. |
| Slow response | CPU inference and first model use can be slow. Check resource contention and Ollama status without starting another model or disrupting the app. |
| Request appears to use a cloud provider | Stop the test, explicitly choose the Ollama provider/model, and inspect client status. Do not send repository content until provider routing is confirmed. |

## Roll back host access

Stop using the Ollama provider in VS Code. Keep the existing project name,
engine, Git selection and CPU/GPU overrides, but remove only the optional
localhost override from your Compose arguments. If you used the temporary port
file, remove that entry instead. Recreate only Ollama with approval; this
briefly interrupts requests but preserves all volumes:

**Windows (PowerShell):**

```powershell
$compose = $compose | Where-Object { $_ -ne 'deploy\docker\compose.ollama-local.yaml' }
$compose = $compose | Where-Object { $_ -ne $customOverride }
& $engine compose @compose config --quiet
& $engine compose @compose up -d --no-deps --force-recreate ollama
```

**macOS/Linux (Bash or Zsh):**

```bash
"$engine" compose "${base_compose_args[@]}" config --quiet
"$engine" compose "${base_compose_args[@]}" up -d --no-deps --force-recreate ollama
```

Verify the project no longer publishes a host port:

**Windows (PowerShell):**

```powershell
& $engine compose @compose ps -a --format 'table {{.Name}}\t{{.Service}}\t{{.State}}\t{{.Ports}}'
```

**macOS/Linux (Bash or Zsh):**

```bash
"$engine" compose "${base_compose_args[@]}" ps -a --format 'table {{.Name}}\t{{.Service}}\t{{.State}}\t{{.Ports}}'
```

Use the OS-specific listener check above to confirm no listener remains. If a
listener is still present, identify whether it is unrelated; do not stop it.
Remove your temporary override file after Compose has been recreated without it:

**Windows (PowerShell):**

```powershell
if ($customOverride -and (Test-Path $customOverride)) {
  Remove-Item $customOverride
}
```

**macOS/Linux (Bash or Zsh):**

```bash
if [ -n "${custom_override:-}" ] && [ -f "$custom_override" ]; then
  rm "$custom_override"
fi
```

Rollback removes host access only. It does not uninstall VS Code extensions,
delete models, remove indexes, stop the app, or delete volumes. Never use
`down --volumes` for rollback.
