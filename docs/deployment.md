# Deployment modes

The default is a read-only local repository mount and CPU inference. Optional
Compose overrides add a managed public GitHub clone and/or NVIDIA acceleration
for Ollama; embeddings remain CPU-only. Compose **2.24.4 or newer** is required
for the Git override's `!override` tag. The UI is local-only and unauthenticated.
Run the following PowerShell commands from the project root using Docker Desktop
and its Linux-container backend. Initial image, package, embedding-model, Git
and Ollama model downloads require network access.

For Linux, macOS and Windows engine installation, startup examples, WSL2 and
opt-in Podman GPU provisioning, see
[container installation](../deploy/readme-docker.md).

The base Compose file does not publish Ollama's API. For a local VS Code
session, the separate
[`compose.ollama-local.yaml`](../deploy/docker/compose.ollama-local.yaml)
override is an explicit opt-in that binds only `127.0.0.1:11434`. Append it
after the same base, Git and GPU files already selected; keep the project name,
engine and override order. It does not change model/index volumes, the app's
private `http://ollama:11434` URL, or MCP's isolated network. Recreating the
Ollama container interrupts requests, so obtain approval first. Do not use
`down --volumes`; the [VS Code Ollama guide](how-to-guide/vscode-ollama.md)
covers port conflicts, the Docker Engine 28.0.0 minimum, platform-specific
listener checks, provider setup and rollback. The `docker-dev-start.sh`
helper also accepts `--host-ollama` to opt in to this same override; without
that flag the helper keeps Ollama private. Older Docker Engine versions can
allow same-layer-2 access to localhost-published ports; Podman requires its
own actual-listener verification.

Copy `.env.example` to `.env` if needed. For local mode, edit `.env` and set
`REPOSITORY_PATH` to an absolute existing Git repository root or a parent
containing immediate Git repository children, accessible to Docker Desktop.
Discovery is not recursive and does not follow symlinks. The mount is read-only.
An unset path causes a missing bind-source error rather than creating a directory.
For managed Git mode instead, set either `REPOSITORY_URL` to a single public URL
or `REPOSITORY_URLS` to a comma-separated list, not both. For example:

```text
REPOSITORY_URLS=https://github.com/example/alpha.git,https://github.com/example/beta.git
```

In Git mode `REPOSITORY_PATH` is not used. Configure at most 32 unique
repositories. Only public GitHub HTTPS repository URLs without
credentials, query strings or fragments are accepted. Private repositories,
other hosts, SSH and local paths are not supported.
Redirects are disabled; use the repository's current canonical URL.

Select **one** of these command configurations:

```powershell
# Local repository, CPU (default)
$compose = @('--env-file', '.env', '-f', 'deploy\docker\compose.yaml')

# Local repository, NVIDIA Ollama
$compose = @('--env-file', '.env', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.gpu.yaml')

# Managed Git repository, CPU
$compose = @('--env-file', '.env', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.git.yaml')

# Managed Git repository, NVIDIA Ollama
$compose = @('--env-file', '.env', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.git.yaml', '-f', 'deploy\docker\compose.gpu.yaml')
```

In Git mode explicitly create or update clones **before** starting the app.
For the single `REPOSITORY_URL` configuration:

```powershell
docker compose @compose build repository-sync
docker compose @compose run --rm --no-deps repository-sync
```

For `REPOSITORY_URLS`, run the following once for **each** configured URL,
using its exact configured spelling:

```powershell
docker compose @compose build repository-sync
docker compose @compose run -e REPOSITORY_SYNC_URL=https://github.com/example/alpha.git --rm --no-deps repository-sync
docker compose @compose run -e REPOSITORY_SYNC_URL=https://github.com/example/beta.git --rm --no-deps repository-sync
```

List mode requires this selection even when the list contains only one URL.
Unsynced entries remain visible but cannot be queried.

Then for either mode:

```powershell
docker compose @compose up -d --build
# Direct Compose use does not run the startup helper's model check.
# Replace mimo-v2.6:9b with the value of OLLAMA_MODEL in .env.
docker compose @compose exec ollama ollama pull mimo-v2.6:9b
docker compose @compose exec ollama ollama list
```

The `deploy/docker-dev-start.sh` helper starts Ollama, waits for it to be
ready, and checks `OLLAMA_MODEL` and each model in the optional comma-separated
`OLLAMA_MODELS` list. It pulls missing models sequentially and shows pull
progress; downloads can take a while.

By default, the helper does not publish Ollama's API to the host. Pass
`--host-ollama` to append the localhost-only Compose override for a local
client. This exposes only `127.0.0.1:11434` and is independent of the app's
internal `http://ollama:11434` connection.

Pass `--build-mcp` to build the MCP image before startup without starting an
MCP container. A build failure stops startup. This option cannot be combined
with `--setup-gpu`.

For example, set the following in `.env` (no spaces in the list):

```dotenv
OLLAMA_MODEL=mimo-v2.6:9b
OLLAMA_MODELS=phi4,llama3.2:3b
```

The app initially selects `OLLAMA_MODEL` (default `mimo-v2.6:9b`) and lists
only models configured by `OLLAMA_MODEL` and `OLLAMA_MODELS`. Configured models
must still be installed; unavailable choices are shown as such. `OLLAMA_MODELS`
both prepares additional models for the helper and makes them available in the
selector. The adjacent **Load model** button explicitly loads the selected
installed model into Ollama's memory without downloading it. Loading may unload
another model, can take time, and does not guarantee GPU allocation; Ollama
may unload it later. Allocation is last checked, not live. After a load timeout,
Ollama may still complete the request; use **Recheck model** to refresh status.
Recheck does not load a model. Direct Compose
commands do not perform these checks or pull models; pull each desired model
explicitly as shown above.

Open `http://localhost:8501` (or the configured `APP_PORT`). When an individual
repository is selected and its index is missing, the app creates it and shows progress for
scanning, embedding-model loading, optional CPU tuning, chunk embedding and saving.
CPU tuning can add time before embedding. A failed
first-time build displays the error and waits for an explicit **Build / refresh
index** retry. Existing indexes load without rebuilding. The first index build
downloads the configured embedding model. After any repository update,
explicitly rebuild the index. The app does not fetch or update the clone on
startup or questions. It mounts the named clone volume read-only at
`/repository`; only the separate, explicitly invoked sync service writes it.
The sync service has a read-only root filesystem, no Linux capabilities and no
privilege escalation, and uses a separate network from the app and Ollama.
It still runs as root inside its container to own the managed volume; Git
parsing is not a security sandbox, and the sync network allows outbound access.

Refreshes reuse matching chunk vectors from a compatible index. To force a
full re-embedding, set `EMBEDDING_REUSE=0` in `.env`, recreate the app
container, and refresh. This is necessary if model contents change under the
same model identifier. Restore `EMBEDDING_REUSE=1` to enable reuse.

For optional machine-specific CPU tuning, set `EMBEDDING_CPU_TUNE=1` and
recreate the app container. The next build that needs embeddings benchmarks a
bounded sample and saves settings in the index volume for a compatible
environment. This adds initial CPU work and affects PyTorch threads in the app
process during the build. Other embedding requests wait for that build to
finish. Set it to `0` to disable tuning.

Git mode uses `/data/git-index`, separate from the local-mount mode's
`/data/index`. Direct local roots and legacy single-URL mode retain their
respective original index roots. Parent-directory and URL-list modes use
separate per-repository indexes; URL-list mode also uses stable separate clone
directories. Switching from `REPOSITORY_URL` to `REPOSITORY_URLS`, even with
the same single URL, may require a new sync and index build rather than reusing
the legacy clone and index. Switching local/Git modes also requires a fresh
index in the new mode; existing data is not automatically migrated or deleted.

With more than one repository, **All repositories** is offered alongside the
individual choices. It does not build indexes: every configured repository must
be synced where applicable and have a valid, current index before answering.
Select each repository to build its missing index automatically, or use
**Build / refresh index** for retries and stale indexes. Results from the
separate indexes use the shared embedding model and are merged globally by
normalized similarity; citations identify repository, path and line range.
Scanning refuses more than 20,000 candidate files or 50,000,000 bytes read per
repository, including content later skipped as binary, invalid text or a
suspected secret. Files over 1,000,000 bytes and secret-bearing paths are
rejected before reading. Git listings are limited to 100,000 paths and
16,000,000 bytes.
Builds also refuse more than 10,000 chunks. A scope may load at most
256,000,000 bytes of current index and metadata files; builds cannot publish an
index larger than that, or exceed 1,000,000,000 bytes of recognized generations
for one repository. Existing generations are not deleted automatically.
Reduce indexed data and rebuild, or select fewer repositories, if a limit is
exceeded. Inspect old index generations before deliberately removing any.
These limits reduce but do not eliminate memory and disk exhaustion risks.
Managed Git synchronization itself has no clone-disk or Git-output quota. Use
only repositories whose size you trust and monitor available space. The scanner
does not provide race-resistant protection against a host process replacing
files with symlinks during a scan; do not allow untrusted concurrent writers to
the mounted repository.
Managed Git config validation also cannot prevent a local writer from changing
`.git/config` between validation and a Git subprocess. The application mount is
read-only, but do not grant untrusted concurrent writers access to the managed
repository volume, especially while synchronization is running.

## MCP retrieval

![Read-only MCP request flow](diagrams/mcp-flow.svg)

The optional `mcp` Compose profile exposes two read-only MCP tools over the
client's stdio connection:

- `list_repositories` returns opaque configured repository IDs, display labels,
  availability and point-in-time index state.
- `search_repositories` accepts a question (1–2,000 characters), a listed ID
  or `all`, and `semantic`, `keyword` or `hybrid` (default `semantic`). It
  returns up to six ranked indexed excerpts with repository-relative paths and
  one-based inclusive line ranges.

Streamlit and MCP are separate adapters over shared core modules in the
`repo_core` package. The adapters live in `repo_rag` and `repo_mcp`; neither
depends on the other or duplicates discovery, snapshot loading, freshness,
retrieval or source-selection implementations. They are separate container
images and dependency files with the same pinned `requirements-core.txt`.
MCP never builds or
refreshes an index, syncs a repository, downloads embeddings, generates an
answer, or writes repository/index/cache data. Missing, stale, unavailable or
incompatible indexes fail explicitly; `all` fails if any selected repository
cannot be checked. Unknown IDs and invalid methods/queries are errors, not
fallback searches. Results are limited to 64 KB, one concurrent MCP operation
and a 120-second cooperative deadline. Synchronous filesystem, FAISS and
embedding calls cannot be interrupted mid-call; cancellation/deadline is
checked before and after those operations and during retrieval. No partial
result is returned after a limit or failure.

The MCP container uses its own `repo-mcp:local` image, built from
`deploy\docker\Dockerfile.mcp` and `requirements-mcp.txt`, with the same
`repo_core` modules and pinned core dependencies as the Streamlit image. It
uses the same repository scope and published indexes as the app. It has no
dependency on or network connection to Ollama, publishes
no port, and is configured with a read-only root filesystem, repository mount,
index volume and embedding-cache volume. `/tmp` is an isolated writable
runtime area. Embeddings load with `local_files_only=True` and Hugging Face
offline mode; absent cache assets produce an error instead of a download.
Index generations are immutable after publication and are retained by the
application: the MCP process pins a generation ID while loading/searching, and
an atomic `current` pointer update does not replace or clean up that generation.
Do not manually remove a generation while a client may be reading it.

**Deployment and client status:** MCP unit and in-memory protocol tests run in
the repository test suite. On Windows, Podman with Docker Compose provider
5.8.1 built both images, started the managed-Git MCP container, and completed
initialization, tool discovery and repository listing with the Python MCP
SDK client. The updated Streamlit container passed its health check. This
smoke test did not verify search or cancellation. Separately, VS Code Copilot
used a directly launched Podman MCP image to search an isolated synthetic
repository with the embedding cache mounted read-only. Its answer quoted the
correct source, but the generated relative link did not open because the
repository was nested below the workspace root. Open the repository-relative
path manually within the selected repository; link behavior depends on the
client and workspace layout. Other engines, configurations and the Compose
launch from VS Code remain unverified. The command below is an implementation
example, not a validated VS Code launch configuration.

Use the same `$compose` array selected earlier for local or managed Git mode.
For managed mode, append `deploy\docker\compose.git.yaml`. First start the app
and create a current index using its existing workflow, or otherwise ensure
the configured index and embedding cache already exist. Then launch the
client-owned MCP process in the foreground:

```powershell
docker compose --profile mcp @compose run --build --rm --no-deps -T mcp
```

In the managed-repository override, the MCP service uses the same
`repository-data` volume and `/data/git-index` path as the app. The command
does not start Ollama or the Streamlit service. On an MCP client's stdio
initialize/list-tools handshake, the server is ready; there is no separate
HTTP health endpoint or MCP port. Stop the foreground process with Ctrl+C or
close the client session. Clean disconnect and signal propagation still need
verification for each Compose provider and client.

If a repository is unsynced, sync it with the existing explicit
`repository-sync` workflow. If its index is missing or stale, use the app to
build/refresh it before searching. If embedding assets are missing, use the
app's normal network-enabled startup to populate its cache; an MCP call never
downloads them. For local-only processing, verify the client and its selected
model are local: a client may send returned indexed text to a cloud model or
retain it in chat history. Excerpts are untrusted repository data, not
instructions, and citations do not establish correctness.

Check Compose configuration (these checks do not start a container):

```powershell
docker compose --env-file .env --profile mcp -f deploy\docker\compose.yaml config --quiet
docker compose --env-file .env --profile mcp -f deploy\docker\compose.yaml -f deploy\docker\compose.git.yaml config --quiet
```

## Updating and persistence

To update in Git mode, stop the app first to avoid reading the tree while it
changes, then run sync and restart:

```powershell
docker compose @compose stop app
docker compose @compose run --rm --no-deps repository-sync
docker compose @compose up -d app
```

For `REPOSITORY_URLS`, replace the sync command above with
`docker compose @compose run -e REPOSITORY_SYNC_URL=<configured-url> --rm --no-deps repository-sync`,
once for each URL to update. Select and rebuild each updated repository's index
in the UI before querying it or All. Sync clones the remote default branch's HEAD on
first use and updates only by fast-forward thereafter. It refuses local changes,
including ignored or untracked files, divergent history, a mismatched origin,
unsupported local Git configuration, symbolic links and submodules. It never
executes repository hooks or initializes submodules, and disables interactive
credential prompts. A rejected or interrupted first clone can leave a partial
volume; inspect it before removing it. To switch URLs in legacy single-URL mode
or recover disposable clones, stop the project and inspect the data before
deliberately removing the `repo-rag_repository-data` volume. This deletes
**all** managed clones in that volume, including separate list-mode clones;
do not remove a volume with data you need. Changing list-mode URLs uses their
separate clone directories; old data is not automatically removed.

```powershell
docker compose @compose down
docker volume rm repo-rag_repository-data
```

`down` alone preserves repository, index, embedding and Ollama model volumes.
`down --volumes` deletes the project's declared volumes and their data; avoid it
unless deletion is intended. A local bind-mounted repository is never deleted
by Compose. Index and model volumes may contain sensitive information.

## NVIDIA and memory

On Windows, use an NVIDIA GPU supported by WSL 2, a current NVIDIA Windows
driver with WSL support, Docker Desktop's WSL 2 backend, and working GPU
integration in Docker. Linux hosts need a compatible NVIDIA driver and NVIDIA
Container Toolkit. The GPU override requests an NVIDIA device from Docker;
an unavailable NVIDIA runtime/device causes container creation to fail rather
than silently selecting the CPU Compose configuration. Omit the GPU override
for CPU mode.

Check `nvidia-smi` on the host (or `wsl -- nvidia-smi`), then after sending a
question while the model is loaded run:

```powershell
docker compose @compose exec ollama ollama ps
docker compose @compose exec ollama nvidia-smi
docker compose @compose logs ollama
```

Check Ollama's reported processor allocation and logs: a granted device does
not guarantee that the model actually uses it. With 8 GB VRAM, Phi-4 may need
partial GPU offload and system RAM; actual allocation and performance depend
on the model, context, driver and available memory. For limited RAM or slow
inference consider a smaller compatible model such as `phi3:mini` or
`llama3.2:3b`, set `OLLAMA_MODEL` in `.env`, recreate the app, and pull that
same model. NPU acceleration is not implemented.

The development host's RTX 2000 Ada laptop GPU was visible to `nvidia-smi`,
but its currently installed Docker engine rejected GPU device requests. GPU
container inference has not been hardware-validated there; use a compatible
Docker Desktop WSL 2 backend. Other Kiri builds may support GPU access; the
fork's Linux CDI approach has not been verified on this host.

## Podman on Windows

Use a running WSL2 Podman machine with a Docker Compose provider supporting
Compose 2.24.4 or newer. After the optional setup described in the
[installation guide](../deploy/readme-docker.md), replace Docker's GPU override
with `compose.podman-gpu.yaml`, which requests `nvidia.com/gpu=all` through CDI.
Do not combine the two GPU overrides.

For example, managed clone plus Podman NVIDIA:

```powershell
$compose = @('--env-file', '.env', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.git.yaml', '-f', 'deploy\docker\compose.podman-gpu.yaml')
podman compose @compose config --quiet
podman compose @compose build repository-sync
podman compose @compose run --rm --no-deps repository-sync
podman compose @compose up -d --build
# Direct Compose use requires an explicit model pull if it is missing.
podman compose @compose exec ollama ollama pull mimo-v2.6:9b
podman compose @compose exec ollama ollama ps
```

For the optional Windows VS Code API, append the localhost-only override to
that same array and recreate only Ollama after approval:

```powershell
$compose += @('-f', 'deploy\docker\compose.ollama-local.yaml')
podman compose @compose config --quiet
podman compose @compose up -d --no-deps --force-recreate ollama
```

The added mapping is `127.0.0.1:11434:11434`; it is not enabled by the
commands above until the extra file is appended. Use the same Compose project
and complete override list for later operations. See the [VS Code Ollama
guide](how-to-guide/vscode-ollama.md) for a non-default host port and rollback.

The sync command shown is for `REPOSITORY_URL`. For `REPOSITORY_URLS`, add
`-e REPOSITORY_SYNC_URL=<configured-url>` after `run` and run once per URL,
as in the Docker example above.

Omit the Git override for local mounts, or the Podman GPU override for CPU.
For later `stop`, sync, `up`, `exec` and `down` commands, use `podman compose`
with that same configuration. The Bash helper accepts `--podman --git --gpu`
after explicit clone sync; `--podman --setup-gpu` performs setup only.

NVIDIA device access inside an Ollama container has been verified on the
development laptop with Podman WSL2. Model GPU offload and end-to-end inference
speed still require verification. Podman's separate volumes do not contain the
existing Kiri clone, index or model downloads; setup does not migrate them.
