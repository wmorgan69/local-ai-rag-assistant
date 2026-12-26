# Deployment modes

The default is a read-only local repository mount and CPU inference. Optional
Compose overrides add a managed public GitHub clone and/or NVIDIA acceleration
for Ollama; embeddings remain CPU-only. Compose **2.24.4 or newer** is required
for the Git override's `!override` tag. The browser UI is local-only; the
separate API is bearer-and-session authenticated and is not published to the host.

## Mermaid renderer

Default Compose includes a browser-free Mermaid renderer shared by
API clients. It has no repository, model or credential mounts and no network;
its only shared mount is a dedicated Unix-socket volume. It runs non-root with
a read-only root filesystem, dropped capabilities, no-new-privileges, a
Unix-only seccomp profile, and CPU, memory and process limits. The API mounts
the socket volume read-only and validates the renderer's identity. The API does
not wait for renderer health at startup.
The startup helper starts the gateway and API first, then attempts to start the
renderer and reports a warning if it fails. A failed preview returns an error
and clients retain the original source. Rebuild both the API and renderer images
when upgrading to this configuration. Starting only `ui-gateway` with raw
Compose does not also start the independent renderer service.

The renderer image is Linux amd64 only. Compose reads the checked-in
`deploy/docker/mermaidx-renderer/seccomp-unix.json` profile; do not disable or
replace it with an unreviewed profile. A synthetic authenticated HTTP-to-PNG
check, network-socket denial and restart recovery passed on Windows with Podman
client 6.2.0/server 6.2.1 and Docker Compose 5.8.1. Docker Engine, rootless
engines, other architectures, production model/credential flows, visual fidelity
and complete accessibility remain unverified. A remote Podman CLI requires a
Linux VM path for a directly supplied seccomp profile; the tested Compose
provider read the checked-in relative profile from the Windows host.

The initializer preserves existing volume contents and fails on unexpected
entries or unsafe permissions. A refused, correctly owned stale socket is
recovered on renderer restart; an active socket is preserved. If recovery
fails, inspect the specific project and volume before taking any action; do
not delete arbitrary sockets or volumes or weaken isolation. See the
[renderer README](../apps/mermaidx-renderer/README.md) for limits, tests and
the image scan's remaining package findings.

## API credential provisioning

Compose's network-isolated Linux `volume-init` generates a Streamlit bearer
token and API verifier in separate persistent named volumes. The API mounts
only the verifier volume read-only; Streamlit mounts only its token volume
read-only. Existing pairs are validated and preserved across starts; missing
halves, mismatches and insecure files or directories fail closed. No host
`.secrets` directory is mounted. Default Compose provisions only Streamlit.
The Avalonia overlay provisions its own token and combined API
verifier in separate volumes; it has no supported per-client rotation procedure.
Its browser connection received a limited local Podman smoke check, not
comprehensive deployment validation; see the
[desktop specification](plans/frontends/dotnet-avalonia-desktop-spec.md).
Enabling that overlay changes the API verifier source and requires an API
restart; jobs and sessions do not survive restart.

Direct/local use instead provisions credentials under `.secrets/` with the
host provisioner below. Do not commit `.secrets/`, add credentials to `.env`,
or put tokens in URLs or frontend assets. The provisioner rejects symlink and reparse-point components,
including Windows junctions, applies and checks POSIX owner-only modes and
ownership, and on Windows uses `icacls` to remove inherited entries, grant the
provisioning identity, and verify the listed DACL and file owner SID. Reads also
check the opened Windows file handle's owner, DACL and resolved path. These
checks are not an effective-access or privileged-user audit. The API and app
images run as UID/GID 1000. These controls do not protect credentials from
administrators or a compromised host. Windows Docker/Podman deployment has
not yet been verified with the new provisioning path.

The credential format uses salted PBKDF2-HMAC-SHA256 verifiers. Existing
SHA-256-only verifier files are incompatible and fail closed without modifying
them. Create fresh credentials rather than reusing those files. For Compose,
follow the explicit credential-volume reset below; for direct/local use, choose
a new restricted output directory such as `.secrets/v2` and update both the
API verifier and Streamlit token paths. Re-create any named clients and
distribute their new tokens. Existing sessions and jobs do not survive restart.

### Fail-closed initializer boundary

The retained host-source validation refuses source credentials unless their containing mount is
a native Linux permission-preserving filesystem (`ext4`, `xfs`, `btrfs`,
`tmpfs` or `overlay`), the source directory is owner-only (`0700`) and both
files are owner-only (`0600`), owned by root or UID 1000. It opens source
files without following symlinks and checks the opened file. Translated/shared
Windows mounts (including `9p` and `virtiofs`) and unverifiable filesystems
are unsupported and fail initialization. A private copied destination does
not make an exposed host source safe. Do not bypass this check or widen modes.
Windows host ACL verification inside this Linux initializer is not available.
Compose does not use this host-source path.

For both fresh and existing `/data` and `/models`, a separate process drops
supplementary groups and runs as UID/GID 1000 to inspect directory read/write/
search access. Index files must be readable and writable, and index symlinks
are rejected. The model cache may contain readable, read-only files and file
symlinks resolving to readable regular files inside the cache; directory links
and links outside the cache are rejected. The check does not write probe files
or mutate existing entries. Inaccessible or unsafe entries, inspection failures
and a 60-second inspection timeout block initialization, with an explicit
backup/migration-or-fresh-volume instruction. Compose requires
successful initialization before starting the API. Only an empty volume's
top-level ownership is initialized; existing data is never automatically migrated.
This is a startup check, not protection against subsequent host permission or
cache-link changes.

Reproduce isolated named-volume checks without real secrets or models:

```powershell
$env:RAG_RUN_VOLUME_CONTAINER_TESTS='1'
python -m pytest tests/deployment/test_volume_runtime.py -q
Remove-Item Env:RAG_RUN_VOLUME_CONTAINER_TESTS
```

The opt-in test uses a cached Python image (`--pull=never`), synthetic native
Linux source checks and unique named volumes. It verifies fresh UID-1000 writes,
pre-existing incompatible data/model entries with unchanged ownership/content,
and rejection of exposed source files/directories and symlinks. It cleans only
its own volumes and image. This does not certify Windows bind-mounted sources
or a full application/model deployment.

### Compose recovery and rotation limitation

There is no online or per-client Compose rotation tool yet. The reset below is
for **base-only deployments**, not deployments using the Avalonia overlay.
The overlay's combined verifier depends on the base pair; resetting only the
base volumes leaves the desktop credentials inconsistent and initialization
fails closed. There is no validated overlay recovery procedure: back up and
review all affected credentials and obtain approval before planning recovery.
Do not delete or change any volumes simply to follow the base-only example.

To reset the base-only Compose pair, stop the project, verify the project and volume names, and
explicitly remove **only** its two credential volumes. This deletes all API
verifiers in that volume, invalidates every client using them, and generates a
new Streamlit pair on the next start. Back up any credentials needed for
investigation before recovery; do not copy them into the image or logs.
For the default `repo-rag` project, after confirming the volume names:

```bash
docker compose --env-file .env -p repo-rag -f deploy/docker/compose.yaml down
docker volume ls
docker volume rm repo-rag_api-secrets repo-rag_streamlit-secrets
bash deploy/docker-dev-start.sh
```

Use the corresponding Podman commands and startup option for Podman. Never use
`down --volumes` for this: it also deletes index/model data. Old credential
volumes from the prior host-copy design may require this explicit reset if
their permissions are incompatible. Restarting the API invalidates in-memory
sessions and jobs.

### Direct/local host provisioning

For direct/local use (not Compose), first run:

```bash
PYTHONPATH=packages/python/src python deploy/docker/api/provision_api_credentials.py --replace
```

For an existing legacy credential directory, provision into a fresh
subdirectory instead:

```bash
PYTHONPATH=packages/python/src python deploy/docker/api/provision_api_credentials.py --replace --output-dir .secrets/v2
```

In that case use `.secrets/v2/api_tokens.json` for `RAG_API_TOKENS_FILE` and
`.secrets/v2/streamlit_api_token` for `RAG_API_TOKEN_FILE`.

The host provisioner replaces the Streamlit credential pair and also provides
named-client add, list and revoke operations for local future clients.
Use `--replace` for the initial Streamlit pair or a pair reset,
`--add-client NAME`, `--list`, and `--revoke-client NAME` with a restricted
output directory. Each client receives a separate token file and verifier entry;
adding or revoking a named client requires an API restart. This command does
not change or rotate Compose volumes. Native-client OS
credential-store integration and effective access inside containers remain
unverified.
`--replace` rotates only the reserved Streamlit pair and preserves valid
named-client entries; it does not revoke those independent named clients.

For direct local use, start Uvicorn separately and configure Streamlit:

```bash
PYTHONPATH=packages/python/src RAG_API_TOKENS_FILE=.secrets/api_tokens.json \
  uvicorn rag_repo.api.server:app --host 127.0.0.1 --port 8000
```

Then run Streamlit with `RAG_API_URL=http://127.0.0.1:8000` and
`RAG_API_TOKEN_FILE=.secrets/streamlit_api_token`. A missing API URL or credential
stops Streamlit rather than silently executing local RAG code.

On Windows PowerShell, start the UI in a second terminal after the API is ready:

```powershell
$env:PYTHONPATH = "packages/python/src;apps/streamlit/src"
$env:RAG_API_URL = "http://127.0.0.1:8000"
$env:RAG_API_TOKEN_FILE = ".secrets/streamlit_api_token"
streamlit run apps/streamlit/src/rag_ui/app.py
```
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
after the same base, Git, hybrid and GPU files already selected; keep the project name,
engine and override order. It does not change model/index volumes, the app's
private `http://ollama:11434` URL, or MCP's isolated network. Recreating the
Ollama container interrupts requests, so obtain approval first. Do not use
`down --volumes`; the [VS Code Ollama guide](how-to-guide/vscode-ollama.md)
covers port conflicts, platform-specific listener checks, provider setup and
rollback. Docker Engine 28.0.0 or newer is required for localhost-published
ports, including the loopback-published UI gateway and the optional
Ollama API; older versions can allow same-layer-2 access. The
`docker-dev-start.sh` helper checks this before
starting Docker. Direct Compose use must meet the same minimum. Podman requires
its own actual-listener verification.

Copy `.env.example` to `.env` if needed. For local mode, edit `.env` and set
`REPOSITORY_PATH` to an absolute existing Git repository root or a parent
containing immediate Git repository children, accessible to Docker Desktop.
Discovery is not recursive and does not follow symlinks. The scanner also
rejects Windows junctions and reparse points before reading repository files.
The mount is read-only.
An unset path causes a missing bind-source error rather than creating a directory.
For managed Git mode instead, set either `REPOSITORY_URL` to a single public URL
or `REPOSITORY_URLS` to a comma-separated list, not both. For example:

```text
REPOSITORY_URLS=https://github.com/example/alpha.git,https://github.com/example/beta.git
```

In Git mode `REPOSITORY_PATH` is not used. To combine a local checkout with
managed repositories, keep `REPOSITORY_PATH` configured, set `REPOSITORY_URL`
or `REPOSITORY_URLS`, and start with `--hybrid`. For example:

```dotenv
REPOSITORY_PATH=C:\path\to\local-ai-rag-assistant
REPOSITORY_URL=https://github.com/wmorgan69/light-controller-simulator.git
```

Hybrid mode mounts the local checkout and managed clone separately, both
read-only. Managed clones must still be explicitly synced before startup. The
32-repository limit applies to the combined local and managed scope. Managed
repositories accept only public GitHub HTTPS URLs without credentials, query
strings or fragments. Private repositories, other hosts, SSH, and local paths
used as repository URLs are not supported.
Redirects are disabled; use the repository's current canonical URL.
The startup helper rejects hybrid configuration without a non-empty local path
and at least one managed URL. Hybrid selector entries and citations are
prefixed `Local -` or `Managed -` to distinguish their origins.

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

# Local checkout plus managed Git repository, CPU
$compose = @('--env-file', '.env', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.git.yaml', '-f', 'deploy\docker\compose.hybrid.yaml')

# Local checkout plus managed Git repository, NVIDIA Ollama
$compose = @('--env-file', '.env', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.git.yaml', '-f', 'deploy\docker\compose.hybrid.yaml', '-f', 'deploy\docker\compose.gpu.yaml')
```

In Git and hybrid modes explicitly create or update clones **before** starting the app.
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
# Replace mimo-v2.6:9b-q4_K_M with the value of OLLAMA_MODEL in .env.
docker compose @compose exec ollama ollama pull mimo-v2.6:9b-q4_K_M
docker compose @compose exec ollama ollama list
```

The `deploy/docker-dev-start.sh` helper starts Ollama, waits for it to be
ready, and checks `OLLAMA_MODEL` and each model in the optional comma-separated
`OLLAMA_MODELS` list. It pulls missing models sequentially and shows pull
progress; downloads can take a while.

The helper includes `compose.avalonia.yaml` by default, starts the gateway and
Streamlit first, then builds and starts the desktop. If desktop
startup fails, the helper reports the failure and exits nonzero while leaving
the gateway running. Use `--streamlit-only` to omit the desktop overlay.
Switching modes does not stop or remove an existing desktop container; stop
that specific container separately if it is no longer needed. Direct Compose
with only `compose.yaml` remains Streamlit-only.

By default, the helper does not publish Ollama's API to the host. Pass
`--host-ollama` to append the localhost-only Compose override for a local
client. This exposes only `127.0.0.1:11434` and is independent of the app's
internal `http://ollama:11434` connection.

Pass `--build-mcp` to build the MCP image before startup without starting an
MCP container. A build failure stops startup. This option cannot be combined
with `--setup-gpu`.

For example, set the following in `.env` (no spaces in the list):

```dotenv
OLLAMA_MODEL=mimo-v2.6:9b-q4_K_M
OLLAMA_MODELS=phi4,llama3.2:3b
```

The app initially selects `OLLAMA_MODEL` (default `mimo-v2.6:9b-q4_K_M`) and lists
only models configured by `OLLAMA_MODEL` and `OLLAMA_MODELS`. Configured models
must still be installed; unavailable choices are shown as such. `OLLAMA_MODELS`
both prepares additional models for the helper and makes them available in the
selector. The adjacent **Load model** button explicitly loads the selected
installed model into Ollama's memory without downloading it. Loading may unload
another model, can take time, and does not guarantee GPU allocation; Ollama
may unload it later. Allocation is last checked, not live. After a load timeout,
Ollama may still complete the request; cancellation can also remain pending
while the API waits for Ollama's response headers. Neither timeout nor
cancellation confirms that Ollama stopped the operation. Use **Recheck model**
to refresh status. Recheck does not load a model. Direct Compose
commands do not perform these checks or pull models; pull each desired model
explicitly as shown above.

Open `http://localhost:8501/streamlit/` (or use the configured `APP_PORT`).
The root `/` is the frontend chooser. When an individual
repository is selected and its index is missing, the app creates it and shows progress for
scanning, embedding-model loading, optional CPU tuning, chunk embedding and saving.
CPU tuning can add time before embedding. A failed
first-time build displays the error and waits for an explicit **Build / refresh
index** retry. Existing indexes load without rebuilding. The first index build
downloads the configured embedding model. After any repository update,
explicitly rebuild the index. The app does not fetch or update the clone on
startup or questions. It mounts the named clone volume read-only at
`/repository`; only the separate, explicitly invoked sync service writes it.
If another session is already building an index, a requested refresh waits for
the single build slot and can be cancelled from the sidebar. Ask is disabled
while a build or queued refresh is active; a refresh waits for the current
session's answer to finish. Answers retained after a newer index is published
are marked as using an earlier index generation.
The sync service uses `deploy/docker/repository-sync/Dockerfile`, a read-only root filesystem,
no Linux capabilities and no privilege escalation, and runs as UID/GID 1000.
It uses a separate network from the app and Ollama and owns `/repository`
through the dedicated sync image/volume layout. Git parsing is not a security
sandbox, and the sync network allows outbound access. Existing root-owned named
volumes require a controlled migration before the non-root sync service can
write them; do not delete or migrate user data implicitly.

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

Git and hybrid modes use `/data/git-index`, separate from the local-mount mode's
`/data/index`. Direct local roots and legacy single-URL mode retain their
respective original index roots. Hybrid local and managed repositories each use
their own index within the Git index root. Parent-directory and URL-list modes use
separate per-repository indexes; URL-list mode also uses stable separate clone
directories. Switching from `REPOSITORY_URL` to `REPOSITORY_URLS`, even with
the same single URL, may require a new sync and index build rather than reusing
the legacy clone and index. Switching local/Git modes or enabling hybrid mode
may require fresh per-repository index builds; existing data is not automatically
migrated or deleted.

With more than one repository, **All repositories** is offered alongside the
individual choices. It does not build indexes automatically: every configured
repository must be synced where applicable and have a valid, current index
before answering. In repository modes, selecting one repository attempts to
build its missing index automatically. Streamlit also offers explicit actions
for an affected repository from its index group without leaving All; Avalonia
requires selecting the individual repository. Results from the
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
opens POSIX files through descriptor-relative, no-follow directory traversal.
On Windows it compares the opened file handle's resolved path with the expected
repository path. Multiply linked files are rejected, and descriptor identity is
checked before and after reading. A final repository-state check aborts a scan
when it detects concurrent changes; do not allow untrusted concurrent writers
to the mounted repository.
Managed Git config validation also cannot prevent a local writer from changing
`.git/config` between validation and a Git subprocess. The application mount is
read-only, but do not grant untrusted concurrent writers access to the managed
repository volume, especially while synchronization is running.

## Python image advisory checks

On 2026-12-22, `pip-audit 2.10.1` checked the installed Python distributions
from the then-deployed API image
`sha256:c6b476934e9843c480170920ad39168ea136e832176a09b409d521283c8b60d2`
and Streamlit image
`sha256:c9f7dfa1dfd96646300f90546660cab5e914b3cca9d8d786f95cf2e960a082a8`.
The API check reported advisories for pip and wheel; the Streamlit check
reported advisories for pip, wheel, setuptools and Pillow. Some advisory rows
were duplicated. The Pillow advisory had no fixed version listed. API's
`torch==2.15.0+cpu` could not be checked against PyPI. These are package-version
matches, not confirmed reachable vulnerabilities. The checks did not cover OS
packages or native libraries bundled in wheels and do not establish license
compliance. Review these findings before release and repeat the checks after
rebuilding images.

The API and Streamlit Dockerfiles now bootstrap a hash-pinned pip for builds,
then remove pip, wheel and the bundled `ensurepip` wheels from the final
runtime filesystem. Streamlit also removes setuptools; the API retains its
pinned setuptools because Torch requires it. These runtime images are not
intended for installing packages or creating Python virtual environments.
The running containers keep their previous contents until rebuilt and
recreated. Pillow's advisory and the renderer's Debian matches remain
unresolved; these changes do not eliminate vulnerable files in inherited image
layers or establish complete scan coverage.

Pillow's upstream fix is not yet in a released version. The current deployment
keeps the released package pending that release; the affected ImageMath
operation has not been demonstrated on this application's image path. A
`pip-audit -r requirements-dev.txt` check on 2026-12-22 reported
`CVE-2026-137940` for Pillow 13.0.0 with no fixed version. The development
requirements audit temporarily excludes only this advisory; it does not fix
Pillow or establish that the affected code is unreachable. The separate PR
dependency review may still report it. When a fixed release is available,
update and validate the dependency, then remove the exception and its
workflow-scope test. The
renderer Dockerfile now removes the unused `mount` package. The tested image
`sha256:6fe593f6ae18321a75f968c5d927c9da0aa42d90f87f49482607aa37daf42855`
was deployed locally and an authenticated API request rendered a PNG. It no
longer matches four rows from the previous high-severity Debian scan; 49 rows
still match its package versions. This comparison is not a new image scan.
Monitor Pillow and Debian advisories, then rebuild, scan and validate updated
images.

On 2026-12-22, a Python package advisory check of the hardened API image
`sha256:843649662716f41dcd2177dbb8ec4d3ef5ca3ff1a807c9c0b2d392aa6fa9fa08`
reported no known advisories among checked distributions, but still skipped
`torch==2.15.0+cpu`. The hardened Streamlit image
`sha256:8443da4fa8c27c621cc0eec9a78781436f04e1abcd53f16cbb1259cc90674ee1`
reported only the Pillow advisory. Both images passed isolated
installer-removal checks; the API imported Torch and the server, and Streamlit
completed its initial script with a read-only filesystem. They were deployed to
the local Podman project along with desktop image
`sha256:7af71a0043017e6bedacd8f7c981cc3164170ac6bd0020a98cb7b97b01eeb26c`.
Both frontend routes returned HTTP 200; an authenticated Streamlit request
rendered a Mermaid PNG, and the desktop credential created an API session.
These images have not been fully scanned for OS and native-library
vulnerabilities.

For this local showcase, the images are built and retained by the container
engine rather than checked into source control. Technical license inventory
checks found copyright files for all 86 installed Debian packages in the
current renderer and all 256 Ubuntu packages in the inspected desktop image.
The previously inspected renderer's seven Python distributions retain license
files or separately supplied notices, and its bundled Mermaid assets have
accompanying notices. The desktop image includes the published NuGet package
licenses and native-library notice bundles. File presence is not a determination
of redistribution obligations: review actual component terms, and establish
whether matching native source or relinking materials are required before
distribution.

## Optional Avalonia desktop

The shared `ui-gateway` serves the chooser at `/`, Streamlit at
`/streamlit/`, and the noVNC desktop at `/avalonia/` on the same
loopback `APP_PORT` (default 8501). The
[`compose.avalonia.yaml`](../deploy/docker/compose.avalonia.yaml) connects the
existing gateway to the desktop on the internal `desktop-backplane`; there is
no separate gateway service or `AVALONIA_PORT`. If the desktop is unavailable,
including when the overlay is absent, the redirected noVNC page request is
expected to return HTTP 503. Future
frontend routes are not implemented.

Both frontends share a browser origin, **not an isolation boundary**. The
desktop is one unauthenticated shared session: anyone with local access can see
and control it. Loopback and Host/Origin checks are not user authentication.
Do not expose it to untrusted networks.

The desktop image pins its .NET SDK and runtime image digests and installs Linux
packages from the Ubuntu snapshot dated 2026-12-20. Frozen packages do not
receive security fixes automatically: review advisories and refresh the image
digests and package snapshot at least monthly and before releases, and sooner
when security advisories require it. The image restores the Linux dependency
graph in NuGet locked mode. The previous NuGet vulnerability check was clean;
the separate supply-chain helper could not complete because of an SDK assembly
conflict. The technical dependency and license inventory was completed on
2026-12-21; findings and remaining decisions are recorded below. This is not a
clean security result or legal sign-off: vulnerability matches remain to be
triaged, and third-party license obligations need approval before
redistribution.

On 2026-12-21, Trivy 0.77.0 scanned the pre-remediation
`repo-rag-avalonia:local` image and then-pinned .NET SDK base image. The
runtime image scan reported 210 vulnerability matches: 8 high, 194 medium and
8 low; 20 matches had a fixed version listed and 190 did not. A repeat scan
of the pinned SDK image reported 190 matches: 8 high, 176 medium and 6 low.
The previously recorded SDK total of 182 was an arithmetic error. Both images had the same
high findings: CVE-2026-150246 in `login.defs` and `passwd` (fixed in
`1:4.17.4-2ubuntu3.2`), plus five Go standard-library findings and one
`golang.org/x/net` finding in the inherited `/usr/bin/pebble` binary. These are
scanner findings, not individually confirmed exploitability assessments; at
that time no dependency changes or suppressions were made. The runtime package inventory
contained 256 Debian packages, each with a `/usr/share/doc/<package>/copyright`
file.

The initial runtime-image license scan recorded 1,385 license detections across
217 identifiers, including copyleft licenses; these detections are not findings
of non-compliance. All 256 installed Debian packages had copyright files in
`/usr/share/doc`. The locked Avalonia graph contains 23 package entries. The
published Linux `.deps.json` contains 15 package libraries, all declaring MIT;
the other eight lock entries are build-time or non-Linux packages. The
Windows-only `Avalonia.Angle.Windows.Natives` package is not in the published
Linux dependency graph.

The Linux SkiaSharp/HarfBuzz packages also provide upstream license and
third-party notice files. Those notices identify bundled material with several
licenses, including BSD, Apache-2.0, FreeType and LGPL. The original publish
output omitted these files. The Avalonia image build now includes a package
attribution file, MIT terms and copyright notices for all 15 published NuGet
package libraries, and the upstream SkiaSharp/HarfBuzz MIT licenses and
third-party notices under `/app`; a disposable image build verified the files
and key license text. The OS package copyright files and .NET runtime license
remain in the image.
Technical inventory and notice packaging are complete, but this is not legal
advice: verify which listed third-party components are present in distributed
binaries and review any corresponding-source, relinking or other obligations
before redistributing the image. The pinned source checkouts, rebuild guidance
and companion-archive generator are documented in
[THIRD-PARTY-SOURCE.md](../deploy/docker/avalonia/THIRD-PARTY-SOURCE.md); they
do not establish which optional components are present or provide legal
sign-off.
`dotnet list apps\dotnet-avalonia\AvaloniaApp\AvaloniaApp.csproj package
--vulnerable --include-transitive --no-restore` reported no known vulnerable
NuGet dependencies, but the separate NuGet supply-chain review helper still
fails with a `NuGet.Frameworks` assembly conflict.

The first remediation pass updated `passwd` and `login.defs` to
`1:4.17.4-2ubuntu3.2` and removed unused `/usr/bin/pebble` from both stages.
Trivy 0.77.0 scans after that pass, before the targeted updates below, reported
200 runtime matches (192 medium, 8 low; 10 with fixes listed) and 180 SDK
build-stage matches (174 medium, 6 low; 72 with fixes listed). Neither merged
stage reported a high or critical match, CVE-2026-150246, or `pebble`. The old
pinned SDK base separately still reported eight high matches.

#### Fixable-match inventory before targeted updates

The following inventory is from Trivy 0.77.0 scans of the above runtime image
and SDK build stage on 2026-12-21. Each listed CVE is a separate scanner match
for every package in its row. Versions are Ubuntu package versions. The
lettered groups are expanded below so the package/version/CVE/fix mapping
remains explicit.

| Stage | Package | Installed | CVEs and fixed versions |
|---|---|---|---|
| Runtime, SDK | `dpkg` | `1.23.7ubuntu1` | CVE-2026-91094: `1.23.7ubuntu1.1` |
| Runtime, SDK | `perl-base` | `5.40.1-7ubuntu0.5` | P6: `5.40.1-7ubuntu0.6`; P7: `5.40.1-7ubuntu0.7` |
| SDK | `perl` | `5.40.1-7ubuntu0.5` | P6: `5.40.1-7ubuntu0.6`; P7: `5.40.1-7ubuntu0.7` |
| SDK | `perl-modules-5.40` | `5.40.1-7ubuntu0.5` | P6: `5.40.1-7ubuntu0.6`; P7: `5.40.1-7ubuntu0.7` |
| SDK | `libperl5.40` | `5.40.1-7ubuntu0.5` | P6: `5.40.1-7ubuntu0.6`; P7: `5.40.1-7ubuntu0.7` |
| SDK | `curl` | `8.18.0-1ubuntu2.8` | C: `8.18.0-1ubuntu2.9` |
| SDK | `libcurl4t64` | `8.18.0-1ubuntu2.8` | C: `8.18.0-1ubuntu2.9` |
| SDK | `libcurl3t64-gnutls` | `8.18.0-1ubuntu2.8` | C: `8.18.0-1ubuntu2.9` |
| SDK | `wget` | `1.25.0-2ubuntu4.4` | CVE-2021-31879, CVE-2026-16599: `1.25.0-2ubuntu4.5` |

- P6: CVE-2025-15649, CVE-2026-148636, CVE-2026-40558.
- P7: CVE-2026-139841, CVE-2026-139842, CVE-2026-139843,
  CVE-2026-139845, CVE-2026-151128, CVE-2026-151129.
- C: CVE-2026-111480, CVE-2026-111481, CVE-2026-111482,
  CVE-2026-111878, CVE-2026-111950, CVE-2026-111951,
  CVE-2026-111952, CVE-2026-111954, CVE-2026-124333,
  CVE-2026-124334, CVE-2026-125700.

The existing snapshot contains all the fixes above. The Dockerfile now pins
`dpkg=1.23.7ubuntu1.1` and `perl-base=5.40.1-7ubuntu0.7` in both stages,
and pins the other listed SDK packages to their fixed snapshot versions. This
removed all 82 matches with scanner-listed fixes.
The SDK stage also purges `git`, `git-man`, and `liberror-perl`: the build
context excludes `.git`, and a no-cache locked restore and publish succeeded
without them. This removed 11 additional SDK matches with no fix listed.
Those were `git` and `git-man` at `1:2.53.0-1ubuntu1.2`, each matched to
CVE-2026-100407, CVE-2026-113408, CVE-2026-114466, CVE-2026-114467 and
CVE-2026-114469, and `liberror-perl` at `0.17030-1`, matched to
CVE-2026-119252.
No blanket upgrade or suppression was used. Rebuilt-image scans on 2026-12-21
reported 190 runtime matches (182 medium, 8 low) and 97 SDK build-stage
matches (92 medium, 5 low). Neither scan listed a fixed version for any
remaining match. A scanner result is not an exploitability assessment, and
the remaining matches still require risk triage. Simulated removal of
selected remaining runtime packages would remove required desktop components:
for example, `nodejs` removes `novnc`, `libz3-4` removes `xvfb`, and
`libavahi-client3` removes `x11vnc`. No comparable safe removal has been
verified for the remaining matches.

The pinned official .NET 11.0 Linux/amd64 base digests were then refreshed.
The SDK base now uses
`sha256:d50f6bd1a60bcc7a16eb0ea542e5663a7ddba5308a35f106c53e5c4465873831`;
the runtime base uses
`sha256:1799541dc189be2b0f17890bfa9900572769342657518de4d0fc2ceba36e76c1`.
Both contain .NET 11.0.1. Trivy 0.77.0 scans of the refreshed bases found no
high or critical matches (108 medium/low in the SDK base and 53 medium/low in
the runtime base), removing the eight high matches previously found in each
old base. Rebuilding with the refreshed digests preserved the final merged
image results above. Package changes still leave superseded files in lower
image layers; the reported scans assess the merged filesystem.

The package-version and removal tests need locally built SDK and runtime
images selected by `RAG_TEST_AVALONIA_BUILD_IMAGE` and
`RAG_TEST_AVALONIA_RUNTIME_IMAGE`; without them those image tests skip. CI also
checks the Dockerfile pins statically but does not build these stages. The
offline noVNC build test still requires a prewarmed cache: changing these
package instructions invalidates cached layers, so first build the current
Dockerfile with network access before attempting that isolated offline test.

#### Remaining matches with no scanner-listed fix

This is the complete package/version/CVE inventory from those two merged-image
scans. **Fixed version: none listed by Trivy** for every row; this does not
prove that no upstream fix exists. R means runtime, S means SDK build stage,
and both means the match occurs in both. Each CVE in a group applies to each
package in its row.

| Stage | Package(s) | Installed version | CVE group |
|---|---|---|---|
| Both | `dash` | `0.5.12-12ubuntu3` | D |
| Both | `gcc-16-base`, `libgcc-s1`, `libstdc++6` | `16-20260322-1ubuntu1.1` | G |
| R | `libgfortran5` | `16-20260322-1ubuntu1.1` | G |
| S | `libatomic1` | `16-20260322-1ubuntu1.1` | G |
| Both | `gpgv` | `2.4.8-4ubuntu3.2` | CVE-2026-105712 |
| R | `libavahi-client3`, `libavahi-common3`, `libavahi-common-data` | `0.8-18ubuntu1.1.26.04.1` | A |
| Both | `libc6`, `libc-bin`, `libc-gconv-modules-extra` | `2.43-2ubuntu2.8` | L |
| Both | `libexpat1` | `2.7.4-1ubuntu0.5` | CVE-2025-66382 |
| R | `libfontenc1` | `1:1.1.8-1build2` | CVE-2026-109908 |
| Both | `libgnutls30t64` | `3.8.12-2ubuntu1.1` | N |
| Both | `libgssapi-krb5-2`, `libk5crypto3`, `libkrb5-3`, `libkrb5support0` | `1.22.1-2ubuntu4.3` | K |
| Both | `libicu78` | `78.2-2ubuntu1.1` | CVE-2026-137326 |
| R | `libjpeg-turbo8` | `2.1.5-4ubuntu4` | CVE-2018-10126 |
| R | `libnode127`, `nodejs` | `22.22.1+dfsg+~cs22.19.15-1ubuntu1` | CVE-2024-21890, CVE-2026-48930 |
| Both | `libp11-kit0` | `0.26.2-2` | CVE-2026-13757, CVE-2026-18938 |
| R | `libpixman-1-0` | `0.46.4-1` | CVE-2023-37769 |
| R | `libpython3.14-minimal`, `libpython3.14-stdlib`, `python3.14`, `python3.14-minimal` | `3.14.4-1ubuntu0.2` | P |
| Both | `librtmp1` | `2.4+20151223.gitfa8646d.1-3` | CVE-2026-112060 |
| R | `libsqlite3-0` | `3.46.1-9ubuntu0.5` | CVE-2026-145576, CVE-2026-145577 |
| Both | `libssl3t64`, `openssl`, `openssl-provider-legacy` | `3.5.5-1ubuntu3.8` | O |
| Both | `libsystemd0`, `libudev1` | `259.9-0ubuntu0.1` | CVE-2026-40228 |
| R | `libxml2-16` | `2.15.2+dfsg-0.1ubuntu0.3` | X |
| R | `libxtst6` | `2:1.2.5-1ubuntu0.1` | CVE-2026-109088 |
| R | `libz3-4` | `4.13.3-1build1` | CVE-2020-19725 |
| Both | `login.defs`, `passwd` | `1:4.17.4-2ubuntu3.2` | CVE-2024-56433 |
| R | `xserver-common`, `xvfb` | `2:21.1.22-1ubuntu1.3` | V |

- D: CVE-2026-102473, CVE-2026-102474.
- G: CVE-2026-114690, CVE-2026-114691, CVE-2026-115455,
  CVE-2026-115456, CVE-2026-125709.
- A: CVE-2025-59529, CVE-2026-145353, CVE-2026-145354.
- L: CVE-2026-121757, CVE-2026-145112, CVE-2026-146837,
  CVE-2026-146838.
- N: CVE-2026-127039, CVE-2026-127040, CVE-2026-67693,
  CVE-2026-88647, CVE-2026-88648, CVE-2026-95184, CVE-2026-95210.
- K: CVE-2026-131917, CVE-2026-131918, CVE-2026-137717,
  CVE-2026-138338, CVE-2026-144713, CVE-2026-144714, CVE-2026-144716.
- P: CVE-2026-0864, CVE-2026-11940, CVE-2026-12345, CVE-2026-19445,
  CVE-2026-19553, CVE-2026-7210.
- O: CVE-2026-120666, CVE-2026-121481, CVE-2026-35190,
  CVE-2026-84785, CVE-2026-88822, CVE-2026-95690.
- X: CVE-2026-137067, CVE-2026-137068, CVE-2026-137069,
  CVE-2026-137072, CVE-2026-137073.
- V: CVE-2026-109091, CVE-2026-109092, CVE-2026-109093,
  CVE-2026-109094, CVE-2026-109903, CVE-2026-50256, CVE-2026-50257,
  CVE-2026-50258, CVE-2026-50259, CVE-2026-50260, CVE-2026-50261,
  CVE-2026-50264, CVE-2026-55999, CVE-2026-88812, CVE-2026-93517,
  CVE-2026-93518, CVE-2026-93519, CVE-2026-93520, CVE-2026-93521,
  CVE-2026-93522, CVE-2026-93523, CVE-2023-5574.

The NuGet supply-chain review helper was retried and still failed because its
loaded `NuGet.Frameworks` conflicts with SDK 11.0.100. Only SDK 11.0.100 was
installed locally, and no safe, repeatable helper-side fix was verified. The
fallback `dotnet list apps\dotnet-avalonia\AvaloniaApp\AvaloniaApp.csproj
package --vulnerable --include-transitive --no-restore` again reported no known
vulnerable packages from the configured NuGet source. This does not replace
the helper's broader supply-chain review.

The resolved Podman Compose configuration places the desktop only on internal
`ui` and `desktop-backplane` networks, publishes no desktop port, and gives it
a read-only filesystem, no Linux capabilities and `no-new-privileges`.
Credential initialization uses `network_mode: none`. The gateway is bound to
`127.0.0.1`, but also joins non-internal `ui-ingress`; the API joins
non-internal `backend`. Seven disposable isolation/credential probes and a
separate Host/WebSocket-Origin gateway test passed. The internal-network probe
verified no non-loopback default route, but these checks do not establish all
egress paths or live Compose service behavior. Docker Desktop/Docker Engine
remains untested on this host. The
desktop is still an unauthenticated shared session and must not be exposed to
untrusted networks.

On 2026-12-21, a user-reported local Podman deployment on an existing project
and approved volumes recreated the rebuilt gateway and Streamlit without
restarting the API or desktop. The superseded Avalonia gateway was stopped,
not removed; other orphans and volumes were left untouched. The landing page
rendered, `/streamlit/` displayed Repository Assistant with index ready, and
`/streamlit/_stcore/health` returned HTTP 200. `/avalonia/` redirected and
noVNC connected, visually displaying the Avalonia app. An invalid Host and a
foreign WebSocket Origin each returned HTTP 403. This limited local Podman
smoke check demonstrated the gateway and frontend entry points. Real-model
quality, Docker Desktop/Docker Engine runtime, optional-service downtime and
formal comprehensive end-to-end behavior remain separate verification areas.
Complete accessibility and network-isolation behavior also remain unverified.

Deployment-only checks on 2026-12-21 passed:

```powershell
$env:APP_PORT = '28539'
podman compose --env-file NUL -f deploy\docker\compose.yaml -f deploy\docker\compose.avalonia.yaml config --quiet
python -m pytest tests\deployment\test_container_images.py tests\deployment\test_shared_gateway.py tests\deployment\test_avalonia_lifecycle.py -q
Get-Content deploy\docker\avalonia\start.sh -Raw | bash -n
```

The Compose configuration validated; the test command reported **20 passed,
6 skipped**; and the startup script passed Bash syntax validation. The skipped
tests are opt-in container tests.

The opt-in runtime checks also passed:

```powershell
$env:RAG_RUN_CONTAINER_TESTS = '1'
python -m pytest tests\deployment\test_container_images.py tests\deployment\test_shared_gateway.py tests\deployment\test_avalonia_lifecycle.py -q -x --tb=short
Remove-Item Env:\RAG_RUN_CONTAINER_TESTS
```

Result: **26 passed**. This covered exact Host and WebSocket
Origin decisions, the synthetic unavailable-desktop 503 response, shared
gateway HTTP/WebSocket forwarding, and desktop startup, required-worker
failure supervision, and SIGTERM shutdown. The desktop lifecycle cases used
the already-cached image in unique containers with `--network none`, no
volumes, host ports or credentials, and limits of one CPU, 768 MiB and 128
PIDs. Gateway containers and their networks were also uniquely named and
resource-limited. Cleanup removes containers by IDs returned only from
successful creation; networks are removed by inspected IDs where available,
or by their unique names only after successful creation. A create failure does
not trigger name-based deletion. No live project resources were touched.

On this Podman host, the first Host/Origin trial on an internal network timed
out on the published host port. Specifically, the initial
`$env:RAG_RUN_CONTAINER_TESTS='1'; python -m pytest tests\deployment\test_container_images.py::test_avalonia_gateway_checks_exact_host_and_upgrade_origin -q`
trial timed out waiting for an HTTP response when its unique network was
internal. Using a unique user-defined bridge network allowed host-port
forwarding. The first bridge retry then saw a connection abort because the
readiness check only waited for TCP acceptance; it now waits for the expected
synthetic HTTP 204 response before exercising the cases, and the final runtime
command passed. A separate initial gateway-config test using `--network none`
failed because the container lacked `/etc/resolv.conf`; moving that check to
a unique internal network supplied the resolver without external
connectivity. The Host/Origin test's bridge is not an egress-isolation test;
no external request was made. Those deployment-only tests did not build the
Avalonia image or run a full Compose deployment. Actual service-down behavior
in Compose, credential
persistence across restarts, complete network isolation, and full
end-to-end behavior remain unverified.

An additional workspace image build and isolated synthetic desktop check ran
on Windows 11 Insider Preview, Podman client 6.2.0/server 6.2.1, with an amd64
Podman VM limited to 2 GiB and 11 CPUs. The build used:

```powershell
podman build --memory 768m --cpu-period 100000 --cpu-quota 100000 -f deploy\docker\avalonia\Dockerfile -t rag-av-final-test-9adefdc5:local .
```

The build passed. A disposable desktop with a synthetic API and test-only
loopback proxy exercised automatic indexing, model loading, an answer and its
source, cancellation, index refresh, browser reload and idle-session expiry.
The final image also displayed warnings for an invalid citation and an
incomplete excerpt. Native 1180-by-760 and 620-by-700 windows were inspected;
an Electron/Chromium browser used 1024-by-768 and 390-by-844 viewports. The
narrow browser scaled the 1280-by-800 remote display rather than changing the
native window. A preliminary Ctrl+A attempt did not select the question text.
A later isolated reproduction found that Playwright `Control+A` synthesized
Shift through noVNC/x11vnc; `Control+a` and native X11 Ctrl+A selected the text.
The original attempt had no input trace, and physical-keyboard behavior remains
unverified. The noVNC canvas did not expose native control
labels in the browser accessibility snapshot. These ad hoc fixture checks did
not use the production gateway, a real API or model, and do not establish
complete accessibility or deployment support. Those fixture checks did not
update the running deployment.

Later on 2026-12-21, the user authorized a desktop-only Podman redeployment.
The existing project and all five selected Compose files were retained. The
new image was built separately, the previous image was retained as
`repo-rag-avalonia-before-20261221-1405:local`, and only the desktop was
recreated:

```powershell
$compose = @('--env-file', '.env', '-p', 'repo-rag', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.git.yaml', '-f', 'deploy\podman\compose.podman-volumes.yaml', '-f', 'deploy\docker\compose.avalonia.yaml', '-f', 'deploy\podman\compose.podman-gpu.yaml')
podman compose @compose config --quiet
podman compose @compose up -d --no-deps --force-recreate --no-build avalonia-desktop
```

Both commands passed. The desktop became healthy on the new image; API,
Ollama, Streamlit and gateway container IDs and start times were unchanged.
The gateway remained bound to `127.0.0.1:8501`. Its chooser, Streamlit health
and noVNC page returned HTTP 200; an invalid Host and foreign WebSocket Origin
each returned 403. The deployed desktop reached API health over its private
network, and a browser connected and reconnected to the same noVNC desktop.
No live question, indexing job or model load was submitted.

The host reported an Intel Core Ultra 9 185H CPU and NVIDIA RTX 2000 Ada
Generation Laptop GPU; GPU model inference was not tested. A fresh
`dotnet list apps\dotnet-avalonia\AvaloniaApp\AvaloniaApp.csproj package --vulnerable --include-transitive --no-restore`
check reported no known vulnerable packages from the configured NuGet source.
Local NuGet metadata declared MIT for 22 packages and referenced a bundled
license file for one; this is not a complete license or native/OS advisory
review.

Additional isolated checks used synthetic data and no project volumes:

```powershell
$env:RAG_RUN_CONTAINER_TESTS = '1'
python -m pytest tests\deployment\test_avalonia_isolated_probes.py -q --tb=short
Remove-Item Env:\RAG_RUN_CONTAINER_TESTS
python -m ruff check tests\deployment\test_avalonia_isolated_probes.py
python -m ruff format --check tests\deployment\test_avalonia_isolated_probes.py
```

The probes reported **5 passed** and both Ruff checks passed. They cover
gateway behavior with mock upstreams, absence of non-loopback default routes
on an internal network, synthetic credential initialization and persistence,
and volume-name collision handling. They do not prove all host-level egress
paths or real Compose service-down behavior.

A separate disposable desktop connected through noVNC to the real Python API
with synthetic service implementations and triggered automatic synthetic
indexing. Direct API requests then exercised synthetic model loading, index
refresh, cross-session generation visibility, cited answers, job ownership
and cancellation. This exploratory fixture is not a real-model, real-indexing
or full browser-driven end-to-end test. Its containers and network were removed
afterward; the running project was not changed.

Another isolated check on 2026-12-21 used the exact deployed desktop image,
the real API, a synthetic Git repository, CPU-only `smollm2:135m`
(`9077fe9d2ae1`) and `sentence-transformers/all-MiniLM-L6-v2` (revision
`1110a243fdf4706b3f48f1d95db1a4f5529b4d41`). The desktop triggered a real
embedding and index build. Direct API requests loaded the model, retrieved the
synthetic README with line numbers, and returned the correct color. The model
did not cite the source, so the API included its uncited-answer warning.
Another session observed an index refresh, and cancelling an answer during
model response returned `cancelled` with backend termination unconfirmed.
This is one ad hoc fixture, not a quality benchmark or a browser-driven
answer test; the temporary scripts and data were removed. The test services
used internal networking during inference, and the shared Ollama service and
its models were not used.

A subsequent disposable noVNC run used the same desktop image and model
versions with a separate synthetic repository and offline model storage.
Playwright sent a question through the desktop; the rendered answer identified
the lantern as blue and displayed the uncited-answer warning. The Sources
section showed `README.md` lines 1–4. This was an ad hoc browser-driven smoke
check, not a cited-answer quality benchmark or a real-model cancellation and
reconnect test. The browser reached a loopback-only test relay, not the
production gateway; the API, model and desktop used a separate internal
network and no shared project volumes.

The configured Podman VM reported 11 CPUs and 2 GiB; its WSL memory readings
reflected a larger shared pool. The isolated API, model and desktop had
respective limits of 1536 MiB, 768 MiB and 512 MiB and one CPU each. Model
downloads used temporary host storage because outbound requests from the test
network timed out. The following complete local suites passed:

```powershell
dotnet build apps\dotnet-avalonia\AvaloniaApp.sln --no-restore
dotnet test apps\dotnet-avalonia\AvaloniaApp.sln --no-build --no-restore
python -m pytest -q
```

The build succeeded, .NET reported **86 passed**, and Python reported
**890 passed, 26 skipped**, with two dependency deprecation warnings. That
run did not verify rendered real-model answers, screen-reader access,
physical-keyboards, Docker or complete security and license review. The later
real-model desktop check above covers answer presentation only.
A later `python -m pytest -q` rerun was stopped after partial progress because
the preceding complete run already covered the application; it has no final
suite result.

On Windows with .NET SDK 11.0.100, a subsequent
`dotnet test apps\dotnet-avalonia\AvaloniaApp.sln --no-restore` passed
**98 existing tests and 6 headless accessibility tests**. The latter check
control names, keyboard focus order and question-form geometry with synthetic
state; they do not establish screen-reader, physical-keyboard or noVNC canvas
accessibility. `dotnet format apps\dotnet-avalonia\AvaloniaApp.sln
--verify-no-changes --no-restore` also passed. The added Avalonia CI job passed
local actionlint validation, but has not been run in GitHub Actions.
Independent code and test-dependency/CI security reviews found no actionable
issues; they did not establish complete license compliance.

A later Windows/Podman run of `node tests\deployment\avalonia-e2e-build.cjs`
passed twice against offline-built current desktop snapshots and a synthetic API.
Another run failed when OCR did not recognize the Stop button. After changing
the test to activate the focused button by keyboard, it passed twice more.
After the answer-presentation changes, the same command passed with a synthetic
running job; OCR detected its progress label and Retrieval phase as well as
the answer text and source. This does not verify rendered Markdown formatting.
It covered a displayed answer and source, cancellation, another client's index
refresh, idle-session expiry, browser reload, viewport scaling and API
reconnection. It also checked that the test relay rejected an unauthenticated
request. This opt-in OCR-based test requires a prewarmed build cache and is not
run in CI; see the [test prerequisites](../apps/dotnet-avalonia/README.md#isolated-novnc-test).
It does not validate the production gateway, real-model cancellation, native
screen readers or host-level isolation. Independent code and security reviews
covered the test harness; an interrupted, hung build can still delay cleanup.

During an earlier redeployment, the running desktop's
`localhost/repo-rag-avalonia:local` image tag was found missing; an older
`docker.io/library` tag could otherwise resolve for the short name. The
missing localhost tag was restored to the then-running image ID without
recreating a service or overwriting the older tag.

On 2026-12-21, the answer-progress and presentation changes were deployed to
the existing Windows/Podman project using the same Compose files listed above:

```powershell
$compose = @('--env-file', '.env', '-p', 'repo-rag', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.git.yaml', '-f', 'deploy\podman\compose.podman-volumes.yaml', '-f', 'deploy\docker\compose.avalonia.yaml', '-f', 'deploy\podman\compose.podman-gpu.yaml')
podman compose @compose config --quiet
podman build --pull=never --network=none --cpu-period=100000 --cpu-quota=200000 --memory=2g -t localhost/repo-rag-avalonia:local -f deploy\docker\avalonia\Dockerfile .
podman compose @compose up -d --no-deps --force-recreate --no-build avalonia-desktop
```

The commands passed; the desktop became healthy on the new image. API, Ollama,
Streamlit and gateway container IDs were unchanged. The gateway remained bound
to `127.0.0.1:8501`; its desktop page and Streamlit health returned HTTP 200,
the desktop reached API health, and an allowed desktop WebSocket connected.
An invalid Host and foreign WebSocket Origin each returned HTTP 403. No
live question or visual accessibility check was performed during deployment.

The same build and desktop-only recreation commands were subsequently used
to deploy the sidebar changes. The new desktop became healthy, the other
service container IDs remained unchanged, and the same page, API health,
WebSocket and Host/Origin checks passed. No live question or visual
accessibility check was performed during this deployment.

### Desktop test evidence

The user subsequently reported using the desktop through noVNC with a model,
asking questions and comparing the UI with Streamlit. They reported that
cancelling an answer and reconnecting worked as expected. Using the keyboard
without a mouse, they reported that Tab and Shift+Tab navigation, visible
focus, dropdowns, expanders, Ask/Stop and errors worked. They could not test a
narrow screen. They also identified sidebar, progress and answer-presentation
differences. The host, browser and exact steps were not provided. The
cancellation report does not establish backend inference termination; the
keyboard checks do not establish screen-reader access or accessibility in
other layouts. Screen-reader and real-use narrow-window accessibility are
untested and deferred for the current noVNC workflow; the earlier synthetic
viewport and headless geometry checks do not establish either.

Separate automated checks on the workspace included:

| Scope | Command | Result |
|---|---|---|
| .NET solution and headless accessibility | `dotnet test apps\dotnet-avalonia\AvaloniaApp.sln --no-build --no-restore --verbosity quiet` | 147 passed after the sidebar changes; synthetic state, not a screen reader. |
| Isolated synthetic desktop through noVNC | `node tests\deployment\avalonia-e2e-build.cjs` | Passed after the sidebar changes; covered the progress label and Retrieval phase, answer and source, cancellation, index refresh, expiry and reconnect. It did not use a real model or verify rendered Markdown or sidebar visual parity. |

These automated results and the user-reported checks cover different
scenarios; neither establishes complete parity or accessibility.

An older deployment needs rebuilding and recreating to use the shared gateway.
Choose the engine, project and overrides intentionally; recreation interrupts active
sessions, and adding the overlay changes the API verifier and restarts the
API. Jobs and sessions do not survive an API restart. Do not remove volumes.
When upgrading an older deployment, inspect for a superseded separate Avalonia
gateway: it may remain running as an orphan and expose the old desktop
endpoint. With approval, stop that specific gateway; do not remove unrelated
orphans or volumes.

From the repository root, after configuring `.env` and explicitly syncing any
managed clone, these PowerShell examples select local-repository CPU mode.
Docker:

```powershell
$compose = @('--env-file', '.env', '-p', 'repo-rag', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.avalonia.yaml')
docker compose @compose config --quiet
docker compose @compose up -d --build
```

Podman, using the same volume override as the startup helper:

```powershell
$compose = @('--env-file', '.env', '-p', 'repo-rag', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\podman\compose.podman-volumes.yaml', '-f', 'deploy\docker\compose.avalonia.yaml')
podman compose @compose config --quiet
podman compose @compose up -d --build
```

For an existing deployment, retain its engine, project and full Git, GPU and
other override selection, and append the Avalonia file. Direct Compose does
not perform the helper's model check or pull models; see the commands above.
The helper selects this overlay by default; pass `--streamlit-only` to omit it.
After startup, use
`http://localhost:8501/avalonia/`, replacing `8501` with `APP_PORT` if set.
Use the same full file list for subsequent Compose operations. Desktop
reconnection and isolation remain unverified; see the
[desktop specification](plans/frontends/dotnet-avalonia-desktop-spec.md).

## MCP retrieval

![Read-only MCP request flow](diagrams/integrations/mcp-flow.svg)

The optional `mcp` Compose profile exposes two read-only MCP tools over the
client's stdio connection:

- `list_repositories` returns opaque configured repository IDs, display labels,
  availability and point-in-time index state.
- `search_repositories` accepts a question (1–2,000 characters), a listed ID
  or `all`, and `semantic`, `keyword` or `hybrid` (default `semantic`). It
  returns up to six ranked indexed excerpts with repository-relative paths and
  one-based inclusive line ranges.

Streamlit and MCP are separate adapters over shared core modules in the
`rag_repo.core` package. The UI lives in `apps/streamlit/src/rag_ui`; the
backend adapters live in `rag_repo.api` and `rag_repo.mcp`. Neither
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
`deploy\docker\mcp\Dockerfile` and `requirements-mcp.txt`, with the same
`rag_repo.core` modules and pinned core dependencies as the backend image. It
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
the repository test suite. Podman 6.2.1/Docker Compose provider 5.8.1 reached
the Linux server. Isolated unique API, app and MCP images were built; direct
runtime containers verified API health, synthetic UID/GID 1000 mode-0600
credentials, read-only repository mounts, no-model Ollama status, Streamlit
HTTP 200 and MCP `list_repositories`/`search_repositories` tool discovery with
`network_mode: none`. A synthetic stdio session called `list_repositories`
through the unchanged MCP image and protocol. Docker Desktop/Docker Engine
daemon and live host-published MCP/Compose secret-mount behavior remain unverified; no real
model was pulled and no real search/answer/cancellation benchmark was run.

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

To update in Git mode, stop the API and every repository-reading client before
syncing, including optional Avalonia and separately launched MCP processes.
Stopping only Streamlit does not stop API indexing or desktop requests. API
restart invalidates active jobs and sessions. Stop separately launched clients.
If `@compose` includes the Avalonia overlay, also stop its desktop first:

```powershell
docker compose @compose stop avalonia-desktop
```

Then stop the base readers, sync, and restart the selected stack:

```powershell
docker compose @compose stop streamlit api
docker compose @compose run --rm --no-deps repository-sync
docker compose @compose up -d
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
but an earlier Docker engine rejected GPU device requests. On 2026-12-25,
Kiri 0.3.4 on WSL 2 exposed that GPU to the existing Ollama container. A
local `qwen3.5:4b` test returned a response and `ollama ps` reported 100% GPU.
This confirms that test model and host only, not GPU allocation for every model
or Kiri installation. The Linux CDI approach remains unverified on this host.

## Container runtime verification status

Podman 6.2.1 with Docker Compose provider 5.8.1 reached the Linux server and
was used for isolated synthetic builds and direct-container runtime checks.
Unique API, app and MCP images were built; a unique synthetic project, network,
volumes and containers were created and then removed explicitly. A synthetic
API session reached repository and model-status endpoints, and an MCP SDK client
listed tools and repository status over `network_mode: none`-equivalent isolated
stdio container execution. Desktop and 390 px mobile browser captures showed
index-missing/no-model states.

Before the switch to in-volume generation, Podman Compose 5.8.1 passed a synthetic credential-and-volume runtime
check after adding `compose.podman-volumes.yaml`. The `volume-init` service
exited successfully, the API and app read separate mode-0600 credential
volumes as UID/GID 1000, API writes reached fresh index/model volumes with UID
1000, API health returned HTTP 200, app/API session and repository discovery
returned HTTP 201/200. On the Windows WSL2 host, Podman did not forward a port published directly
from an internal-only network. This observed limitation is also relevant to
Docker: the internal-only `ui` network does not actually publish the Streamlit
host port. The base Compose configuration uses the existing non-root,
read-only gateway for both Docker and Podman. It is the only UI service
published, at host loopback `APP_PORT` to gateway port 8080, and forwards
`/streamlit/` HTTP/WebSockets to `streamlit:8501` over `ui`. Streamlit remains attached only to
internal `ui`, with no host-published port or direct ingress/egress. The
gateway joins `ui` and `ui-ingress` and has no credential, repository or data
mounts; the Podman override contains volume and initializer settings. The
gateway returns HTTP 403 unless the
`Host` header is `localhost` or `127.0.0.1` with the configured port;
custom hostnames are rejected. Use `localhost` or `127.0.0.1` in the browser.
WebSocket upgrades require a matching local Origin. Streamlit also provides
its own Origin protection. The gateway additionally serves `/` and, with the
optional overlay, `/avalonia/` over the private desktop backplane. Docker Engine 28.0.0 or
newer remains required.
The later [local Podman smoke check](#optional-avalonia-desktop) verified the
gateway and frontend entry points, but not full end-to-end behavior.
A test-only injected embedding fixture can exercise synthetic index publication
through tests. It does not set a production environment flag and did not
download or run a real model.

Docker Desktop/Docker Engine daemon validation was unavailable on this host. The earlier test used
host-to-volume copies; it is not evidence for the revised in-volume generation
or Windows deployment. Docker Desktop/Docker Engine and the complete revised Podman Compose flow
still need validation beyond the later local smoke check. Existing data/model
volume contents are not rewritten.
On 2026-12-19, revised in-volume initialization and restart passed isolated
Podman named-volume checks and an actual API-image initializer smoke test;
the API and Streamlit images built. This did not test full Compose startup.

## Podman on Windows

Use a running WSL2 Podman machine with a Docker Compose provider supporting
Compose 2.24.4 or newer. After the optional setup described in the
[installation guide](../deploy/readme-docker.md), replace Docker's GPU override
with `compose.podman-gpu.yaml`, which requests `nvidia.com/gpu=all` through CDI.
Do not combine the two GPU overrides.

For example, managed clone plus Podman NVIDIA:

```powershell
$compose = @('--env-file', '.env', '-f', 'deploy\docker\compose.yaml', '-f', 'deploy\docker\compose.git.yaml', '-f', 'deploy\podman\compose.podman-volumes.yaml', '-f', 'deploy\podman\compose.podman-gpu.yaml')
podman compose @compose config --quiet
podman compose @compose build repository-sync
podman compose @compose run --rm --no-deps repository-sync
podman compose @compose up -d --build
# Direct Compose use requires an explicit model pull if it is missing.
podman compose @compose exec ollama ollama pull mimo-v2.6:9b-q4_K_M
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
Keep the Podman volumes override for its volume and initializer settings. The
base Compose configuration provides the loopback-published UI gateway for both
Docker and Podman. It forwards HTTP and WebSocket traffic to
the app without publishing the API or Ollama.
For later `stop`, sync, `up`, `exec` and `down` commands, use `podman compose`
with that same configuration. The Bash helper accepts `--podman --git --gpu` for managed-only mode or
`--podman --hybrid --gpu` for local-plus-managed mode after explicit clone sync;
`--podman --setup-gpu` performs setup only.

NVIDIA device access inside an Ollama container has been verified on the
development laptop with Podman WSL2. Model GPU offload and end-to-end inference
speed still require verification. Podman's separate volumes do not contain the
existing Kiri clone, index or model downloads; setup does not migrate them.
