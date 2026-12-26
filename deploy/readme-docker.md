# Container installation

This application runs Linux containers. Choose a Docker or Podman engine with
Compose; you do not need both. CPU inference does not require a GPU. The
Linux and macOS instructions below have not been verified on those platforms.

For the deployment topology, see the [combined diagram](../docs/diagrams/architecture/docker-compose.svg)
and the [frontend](../docs/diagrams/architecture/compose-frontend-ingress.svg) and
[backend](../docs/diagrams/architecture/compose-backend-infrastructure.svg) layers.

Run commands from the repository root. Bash examples require Git Bash on
Windows, or Bash on Linux or macOS, with the appropriate CLI available.
Reopen your terminal and VS Code after installation so they receive the new
PATH. Initial installation, images, Git clones and model downloads require
internet access. Allow substantial disk space and RAM for models.

## Contents

- [Linux and macOS](#linux-and-macos)
- [Windows](#windows)
  - [Quick install](#quick-install)
  - [Prepare WSL2](#1-prepare-wsl2)
  - [Docker Desktop](#2a-docker-desktop)
  - [Podman Desktop](#2b-podman-desktop)
    - [Optional NVIDIA setup](#optional-nvidia-setup)
  - [Start this project](#3-start-this-project)
  - [Existing installations and troubleshooting](#existing-installations-and-troubleshooting)

## Linux and macOS

1. Install one engine and start it:
   - **Linux:** follow the [Docker Engine installation guide](https://docs.docker.com/engine/install/)
     or install [Podman Desktop and Podman](https://podman-desktop.io/docs/installation/linux-install).
   - **macOS:** install [Docker Desktop](https://docs.docker.com/desktop/setup/install/mac-install/)
     or [Podman Desktop](https://podman-desktop.io/docs/installation/macos-install).
     For Podman, create and start its Linux virtual machine and configure a
     Compose provider. Ensure the container engine can access the repository
     path through its file-sharing settings.

   Verify `docker version` and `docker compose version`, or `podman version`
   and `podman compose version`. The managed-clone override requires a Docker
   Compose provider supporting `!override` (Compose 2.24.4 or newer); do not
   assume every `podman-compose` implementation supports it.

2. From the project root, create `.env` only if it does not exist:

   ```bash
   if [ ! -f .env ]; then cp .env.example .env; fi
   ```

   Edit `.env` and replace the example Windows `REPOSITORY_PATH` with an
   absolute path on your machine to a Git repository root or a parent containing
   immediate Git repository children. Discovery is not recursive; the mount is
   read-only. Alternatively, configure `REPOSITORY_URL` or `REPOSITORY_URLS`
   for managed public GitHub clones, not both. To use local and managed
   repositories together, keep `REPOSITORY_PATH`, configure a managed URL, and
   start with `--hybrid`.

3. If using a managed clone, explicitly sync it before startup. For a single
   `REPOSITORY_URL` with Docker and CPU mode:

   ```bash
   docker compose --env-file .env -p repo-rag -f deploy/docker/compose.yaml -f deploy/docker/compose.git.yaml build repository-sync
   docker compose --env-file .env -p repo-rag -f deploy/docker/compose.yaml -f deploy/docker/compose.git.yaml run --rm --no-deps repository-sync
   ```

   For Podman, use `podman compose` instead. For `REPOSITORY_URLS`, sync each
   configured URL separately with `-e REPOSITORY_SYNC_URL=<URL>` on the `run`
   command; see the [deployment guide](../docs/deployment.md). Startup never
   syncs a clone automatically.

4. Start with the Bash helper:

   ```bash
   bash deploy/docker-dev-start.sh             # Docker, local repository
   bash deploy/docker-dev-start.sh --podman    # Podman, local repository
   ```

   Run the command for your engine and add `--git` for a previously synced
   managed-only clone or `--hybrid` to include the local checkout too. The
   helper checks `OLLAMA_MODEL` and optional `OLLAMA_MODELS`,
   pulls missing models with progress, and starts both frontends. Add
   `--streamlit-only` to omit the desktop overlay on a lighter installation.
   The gateway starts before the desktop; a desktop startup failure is
   reported and leaves the gateway running. Open
   `http://localhost:8501` or the port configured by `APP_PORT`. Both Docker
   and Podman route UI traffic through the same read-only, non-root gateway,
   published as `127.0.0.1:${APP_PORT:-8501}:8080`. It joins `ui` and
   `ui-ingress`: `/` is the frontend chooser and `/streamlit/` forwards
   HTTP/WebSockets to `streamlit:8501`. Streamlit remains only on internal
   `ui`, with no host port or direct ingress/egress. The
   Podman override contains volume and initializer settings. The gateway
   returns HTTP 403 for custom hostnames: use `localhost` or `127.0.0.1`
   with the configured port. WebSocket upgrades require a matching local
   Origin. Streamlit also provides its own Origin protection. Ollama's port is
   not published to the host by default. To
   expose Ollama to a local client,
   add `--host-ollama` to the same command; this opts into
   `127.0.0.1:11434` only. Check that the port is free first. The helper
   requires Docker Engine 28.0.0 or newer for Docker; with Podman, verify the
   actual host listener. See the [VS Code Ollama integration guide](../docs/how-to-guide/vscode-ollama.md)
   for detailed setup and validation.

The examples use CPU inference. On Linux, NVIDIA acceleration requires a
working NVIDIA driver and correctly configured container runtime or CDI
devices; the helper's `--gpu` selects the corresponding NVIDIA override.
Linux GPU deployment has not been verified here. The `--setup-gpu` helper is
specifically for a Podman **Windows WSL2** machine and must not be used as a
Linux or macOS setup procedure. On macOS, these Linux containers do not provide
verified Apple GPU acceleration; use CPU mode. Model size, host architecture,
available memory, virtualization and container image/dependency compatibility
affect whether a deployment works and how fast it runs; Apple Silicon and Intel
Mac deployments have not been verified.

## Windows

For NVIDIA inference on Windows, use WSL2, a supported NVIDIA GPU and a current
Windows NVIDIA driver. Do not install a Linux NVIDIA display driver inside WSL.
Phi-4 cannot fit entirely in an 8 GB GPU's VRAM and may partially offload to
system RAM. Run PowerShell commands from the repository root.

### Quick install

1. Install **one** container engine: [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/)
   or Podman Desktop from PowerShell:

   ```powershell
   winget install --exact --id RedHat.Podman-Desktop
   ```

2. If using a GPU, set up WSL2, reboot if prompted, and install the current
   NVIDIA Windows driver. Open Podman Desktop and create/start its WSL2 machine
   and Docker Compose provider, or configure Docker Desktop to use its WSL2
   engine. See the detailed sections below for prerequisites.
3. From the project root, copy `.env.example` to `.env` if needed and configure
   `REPOSITORY_PATH` for a local Git root or parent of immediate Git repositories,
   or choose `REPOSITORY_URL` for one public GitHub clone or `REPOSITORY_URLS`
   for a comma-separated list (not both URL settings). To include a local
   repository with managed clones, keep `REPOSITORY_PATH` configured and use
   the `--hybrid` startup option.
4. For Podman **CPU** inference, skip GPU setup and start the app in Git Bash:

   ```bash
   bash deploy/docker-dev-start.sh --podman
   ```

   For Podman **GPU** inference, run the setup once, then start the app:

   ```bash
   bash deploy/docker-dev-start.sh --podman --setup-gpu
   bash deploy/docker-dev-start.sh --podman --gpu
   ```

   For Docker Desktop, use `bash deploy/docker-dev-start.sh` for CPU or
   `bash deploy/docker-dev-start.sh --gpu` when GPU support is configured.
   For managed Git clones, explicitly sync them first as described in the
   [deployment guide](../docs/deployment.md), then add `--git` for managed-only
   mode or `--hybrid` to include the local repository too. Startup never syncs
   repositories automatically.

5. Start with the helper command above. It waits for Ollama and pulls the
   configured answer model and optional additional `OLLAMA_MODELS` only if
   missing, showing progress; downloads may take a while.
   Open `http://localhost:8501/streamlit/` (or use the configured `APP_PORT`);
   a missing index is created when an individual
   repository is selected. All repositories requires every repository's valid,
   current index and does not build indexes automatically.

The setup and start commands assume Git Bash, the Podman machine is running,
and Podman has a Compose provider. The GPU setup command is Podman-only, opt-in,
and exits without starting the app. Continue with the engine-specific details
below for verification and troubleshooting.

### 1. Prepare WSL2

Enable hardware virtualization in your firmware if necessary. Check WSL:

```powershell
wsl --status
wsl --list --verbose
```

If WSL is not installed, run the following in an elevated PowerShell terminal,
follow the prompts and restart Windows if requested:

```powershell
wsl --install
wsl --update
```

Follow [Microsoft's WSL installation guide](https://learn.microsoft.com/windows/wsl/install)
for prerequisites and troubleshooting. GPU access requires WSL2, not WSL1 or
Podman's Hyper-V machine provider. Check the Windows driver with `nvidia-smi`.

### 2A. Docker Desktop

Install [Docker Desktop for Windows](https://docs.docker.com/desktop/setup/install/windows-install/),
following its current system requirements. Review the
[subscription terms](https://docs.docker.com/subscription/desktop-license/),
especially for commercial use.

1. Start Docker Desktop and complete onboarding.
2. Select the **WSL 2 based engine** and **Linux containers**.
3. If another engine was previously installed, check the selected Docker context
   rather than assuming `docker` now targets Docker Desktop.

```powershell
docker context ls
docker version
docker compose version
```

Use Compose **2.24.4 or newer** for the managed-clone override. Select the Docker
Desktop Linux context shown by `docker context ls` only when you intend to change
the target engine.

For GPU mode, follow Docker's
[Windows GPU prerequisites](https://docs.docker.com/desktop/features/gpu/).
This project's opt-in `--setup-gpu` installer is for **Podman**, not Docker
Desktop; Docker Desktop manages its own GPU integration.

### 2B. Podman Desktop

Install using the [official Windows instructions](https://podman-desktop.io/docs/installation/windows-install),
or WinGet:

```powershell
winget install --exact --id RedHat.Podman-Desktop
```

1. Open Podman Desktop and complete Podman engine installation.
2. Create and start a **WSL2** Podman machine during onboarding.
3. Set up a **Docker Compose provider** through Podman Desktop. This project uses
   Docker Compose's `!override` support, so use Compose 2.24.4 or newer rather
   than assuming every `podman-compose` implementation accepts the files.

Verify the client, running machine, selected connection and Compose provider:

```powershell
podman version
podman machine list
podman system connection list
podman compose version
```

If a machine exists but is stopped, use `podman machine start`. Do not create a
second machine or change rootful/rootless connections blindly: each connection
can have different containers and volumes.

#### Optional NVIDIA setup

With the WSL2 machine running, execute in Git Bash from the repository root:

```bash
bash deploy/docker-dev-start.sh --podman --setup-gpu
```

This explicitly authorized setup:

- Checks NVIDIA visibility in the selected Podman machine.
- Installs missing NVIDIA Container Toolkit packages in a Fedora-based machine
  using pinned package versions and NVIDIA package-signature checking.
- Generates `/etc/cdi/nvidia.yaml` and lists CDI devices.
- Pulls the project's Ollama image if missing and runs a disposable `nvidia-smi`
  container with `nvidia.com/gpu=all`.
- Exits without starting the app, fetching a repository or migrating data.

The command needs noninteractive `sudo` access inside the machine, not a
privileged application container. An existing toolkit is reused. Normal app
startup never installs system packages. Re-run setup after a driver update to
regenerate CDI. It does not update Windows drivers, enable WSL, start a stopped
machine or change your default connection/context. It modifies the selected
machine's NVIDIA repository configuration only when installing a missing toolkit.
For other machine distributions, use the
[official Podman GPU guide](https://podman-desktop.io/docs/podman/gpu).

This project's setup has verified NVIDIA access inside an Ollama container on
the development laptop. This proves device access, **not** GPU model inference
or a particular answer speed.

### 3. Start this project

Create `.env` only if you do not already have one:

```powershell
if (-not (Test-Path -LiteralPath '.env')) {
    Copy-Item -LiteralPath '.env.example' -Destination '.env'
}
```

Configure `REPOSITORY_PATH` for a read-only local mount, or either
`REPOSITORY_URL` or `REPOSITORY_URLS` for managed public GitHub clones. Keep
both configured and use `--hybrid` to include a local checkout alongside the
managed clones. The [deployment guide](../docs/deployment.md) covers
per-URL explicit sync, all override combinations and model downloads.

The Bash startup helper supports:

```bash
# Default: Docker, local repository, CPU.
bash deploy/docker-dev-start.sh

# Podman, local repository, CPU.
bash deploy/docker-dev-start.sh --podman

# Lighter installation without the Avalonia desktop.
bash deploy/docker-dev-start.sh --podman --streamlit-only

# Podman, NVIDIA, managed clone (sync the clone first as documented).
bash deploy/docker-dev-start.sh --podman --git --gpu

# Podman, NVIDIA, local checkout plus managed clone (sync first).
bash deploy/docker-dev-start.sh --podman --hybrid --gpu

# Also build the MCP image without starting an MCP container.
bash deploy/docker-dev-start.sh --podman --git --build-mcp
```

Use `--gpu` without `--podman` for Docker's NVIDIA override. Omitting `--gpu`
selects CPU configuration; a requested but unavailable GPU fails explicitly.
The helper checks the configured answer model and optional additional models,
pulling missing models with progress; it does not automatically sync a managed
clone. The optional `--build-mcp` builds the MCP image before startup; the MCP
client launches its container separately. It cannot be combined with
`--setup-gpu`. Keep the same engine, connection and
Compose overrides for later commands.
The UI gateway binds only to `127.0.0.1`; Ollama has no published host
port. Docker Engine 28.0.0 or newer remains required for Docker loopback
publication.

### Avalonia desktop

The helper includes the Avalonia overlay by default. It adds `/avalonia/` to the same gateway and uses noVNC
over a private desktop backplane. It does not publish a separate desktop port.
With `--streamlit-only` or direct Compose without the overlay, the route is
expected to redirect to a noVNC page request that returns HTTP 503. Both frontends
share a browser origin, not isolation; the desktop is one unauthenticated shared session.
Loopback is not user authentication. Future frontend routes are not implemented.

A live Windows Podman deployment passed gateway and frontend smoke checks,
including repeated frontends and deployed Mermaid rendering. Real-model quality,
formal end-to-end testing and Docker Desktop/Docker Engine runtime remain
separate verification areas. An older deployment must be
rebuilt and recreated to use the gateway; this can interrupt active sessions.
Switching to `--streamlit-only` does not stop or remove an existing desktop
container; stop that specific container separately if it is no longer needed.
See the [Docker and Podman overlay commands](../docs/deployment.md#optional-avalonia-desktop)
and choose the same engine, project and other overrides as your deployment.

### Existing installations and troubleshooting

- **Kiri versus Podman:** installing Podman does not necessarily change the
  Docker context. `--podman` explicitly invokes Podman and never falls back to
  Docker. `docker` may still target Kiri, even when Kiri is stopped.
- **Storage:** Kiri, Docker Desktop and Podman have separate storage. Switching
  engines does not transfer the clone, index, embedding cache or Ollama models,
  even if volume names match. Existing Kiri data is not deleted or migrated by
  this setup. Plan migration or new downloads before starting a replacement.
- **PATH:** the startup helper can find Podman in its standard per-user Windows
  installation when Git Bash has an outdated PATH. For other installation paths
  or direct `podman` commands, reopen the terminal/VS Code and check
  `Get-Command podman`. The helper never substitutes another engine.
- **GPU failures:** check host `nvidia-smi`, WSL2 machine status and
  `podman machine ssh /usr/lib/wsl/lib/nvidia-smi`. Re-run the opt-in setup to
  refresh CDI. Inspect errors rather than falling back silently to CPU.
- **Model performance:** inspect `ollama ps` and Ollama logs after an actual
  model request to distinguish CPU, partial GPU and full GPU allocation.
- **Ports and memory:** do not run replacement stacks on the same host port.
  Running several engines also consumes additional RAM; stop only resources you
  own and intentionally choose to stop. Never use `down --volumes` to resolve
  connectivity or GPU problems.
