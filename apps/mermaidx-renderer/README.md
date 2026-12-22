# Restricted browser-free Mermaid renderer

This component is included in default Compose and synthetically
tested with an authenticated API client. See the
[deployment guide](../../docs/deployment.md#mermaid-renderer) for verified
platforms and remaining deployment limitations.

## Protocol and identity

`server.py` listens only on `/run/mermaid/renderer.sock`. The runtime process is
UID **10001**, primary GID **1000**. Deployment must provision its directory with
owner `10001:1000`, mode **0710**. The socket has the same owner and mode **0660**.
The service itself rejects existing sockets and removes only its own socket on
graceful shutdown. The Compose entrypoint may remove a correctly owned stale
socket after a refused connection and a second identity check; it preserves
active sockets and rejects unexpected entries.

Only Linux `SO_PEERCRED` UID **1000** clients are accepted. Each connection sends
one four-byte big-endian unsigned byte length followed by strict UTF-8 Mermaid
source (1–4096 bytes). The response is the same framing followed by PNG bytes,
or four zero bytes on failure. Unauthorized peers are closed without a response.
Clients must keep the connection open until receiving the response: EOF or
additional input cancels the child. There is no persistent connection protocol.
Only one request is active; other authenticated connections receive failure.

The 12-second total request deadline includes reading the frame and rendering.
Disconnect, deadline and service shutdown cancel and reap the subprocess session.
Child stdout is bounded to 4 MiB and stderr to 4096 bytes; stderr is discarded,
and neither source nor upstream exception messages are logged.

## Rendering and limits

The pinned pipeline is mermaidx **0.11.4** → svg-hush **0.1.0** → structural
resource validation → NovaSVG **0.11.6** → PNG validation. It uses QuickJS-NG
**0.18.0.2**, not a browser. Configuration directives, front matter and explicit
image nodes are unsupported. SVG-hush disables all `data:` URL types.

SVG-hush is **not a security boundary**: it can retain relative image references.
The additional gate rejects documents rather than modifying drawing semantics.
DefusedXML rejects DTDs/entities and unexpected elements/namespaces; tinycss2
parses CSS tokens (including escapes and nested functions). Only pure local
`#fragment` href/URL references are allowed. Missing fragments are harmless and
allowed, since Mermaid's sequence styles contain unused fragment references.
External, relative, filesystem, network and data resources, image elements,
scripts, event handlers, HTML, XML base attributes, CSS imports and unsupported
CSS functions/rules fail closed if retained after sanitization. Drawing rules,
safe keyframes and local marker references are preserved without custom CSS
rewriting. Unsupported diagrams/styles fail rather than falling back to another
renderer. Synthetic flowchart, sequence, class, state and ER diagrams produce PNG;
visual fidelity and the full Mermaid feature matrix remain unverified.

Generated and sanitized SVG are each capped at 8 MiB before NovaSVG parsing.
Natural dimensions must be finite and positive; rounded dimensions are bounded
to 2048 each and 4,194,304 pixels **before bitmap allocation**. PNG output is
capped at 4 MiB and checked for chunk CRCs, dimensions and complete framing both
in the worker and server. This is not a complete PNG decode. PNG encoded size
cannot be known before encoding; bounded pixels and child memory limit that
allocation. SVG generation/sanitization also allocate before their byte checks.

Each child receives 384 MiB address-space, eight-second CPU, zero core/file-size
and 32-file-descriptor limits. The subprocess has a minimal environment, no
repository source mount and no secrets. Limits and sanitization do not replace
OS-level isolation against native-library vulnerabilities.

## Deployment prerequisites

Build from the repository root:

```powershell
podman build --platform linux/amd64 -f deploy\docker\mermaidx-renderer\Dockerfile -t localhost/rag-mermaidx-candidate:20261222 .
```

The Python 3.11.18 slim Trixie base is digest pinned, and all seven Python
packages/wheels are version/hash pinned with binary-only installation. The
Dockerfile copies only the two service source files and dependency lock; its
specific dockerignore also includes the required third-party notices and
excludes unrelated files. Build-only pip, setuptools, wheel and packaging are
removed after installation. Network access is necessary only during package
acquisition/build. No browser, model, repository data or credentials are
copied into the image.

Deployment must supply **network none**, a read-only root filesystem, all
capabilities dropped, `no-new-privileges`, the checked-in Unix-only seccomp
profile, private
PID/IPC/network namespaces, no host sockets/devices and no additional data,
repository or credential mounts. Supply only the shared socket directory,
preferably bounded/noexec/nosuid/nodev, with its prescribed ownership/mode.
Bound the container to 512 MiB memory, one CPU and 32 PIDs (or stricter verified
values); do not give the service capabilities or root privileges. A separate
deployment initializer can provision the directory; it is not the renderer.
Startup independently checks identity, directory/socket conditions, no-new-privs,
seccomp, zero effective/permitted/bounding capabilities, read-only root and only
the loopback network interface. These checks cannot attest every deployment
mount, namespace, cgroup or seccomp-policy choice; deployment review remains
mandatory. Verify UID mappings on the actual container engine.

The synthetic Podman tests create uniquely named, isolated containers/volumes,
provision the directory separately and remove their own resources. They do not
touch running application containers. On this remote Podman, tmpfs `uid=`
options are unsupported, so the test uses a separately provisioned named volume.
The Compose integration uses a dedicated named socket volume and rejects unsafe
contents. Its recovery checks do not replace operator review of unexpected
volume contents.

## Validation and remaining gates

```powershell
python -m pytest tests\apps\mermaidx-renderer -q
$env:MERMAIDX_CONTAINER_TESTS='1'
$env:MERMAIDX_RENDERER_IMAGE='localhost/rag-mermaidx-candidate:20261222'
python -m pytest tests\apps\mermaidx-renderer -q
Remove-Item Env:\MERMAIDX_CONTAINER_TESTS, Env:\MERMAIDX_RENDERER_IMAGE
python -m ruff check apps\mermaidx-renderer tests\apps\mermaidx-renderer
python -m ruff format --check apps\mermaidx-renderer tests\apps\mermaidx-renderer
```

The opt-in suite requires the image tag above. It exercises real authenticated
Unix sockets, five diagram types, malformed/configuration/byte-limit failures,
unauthorized peers, offline native rendering, child deadlines/cancellation/output
caps, relative-resource rejection and graceful socket cleanup. Unit tests cover
malicious SVG/CSS, dimensions, corrupt PNG, busy clients and disconnect cleanup.

Remaining verification includes complete base-image vulnerability and
license/redistribution review, production model/credential flows, and visual
fidelity checks. A
Python package advisory audit does not establish that the base image or native
dependencies have no vulnerabilities. A local Trivy 0.77.0 scan of the Trixie
candidate on 2026-12-22 reported no critical and 53 high-severity Debian
package findings; none listed a fixed version. These are package-level findings,
not confirmed reachable vulnerabilities, and coverage of native code bundled
inside wheels is not established.

On 2026-12-22, a `pip-audit 2.10.1` check of all seven installed Python
distributions in the then-deployed renderer image `sha256:d329594c5caf32a886cb9499acc8ddc3e00b85d7c821a5eb6d32d899dc7b9689`
reported no known Python package advisories. The 21 distinct Debian
package/version pairs in the candidate's high-severity findings also matched
that image's installed packages. This comparison is not a full scan
of that image or an assessment of exploitability.

The renderer Dockerfile removes the unused Debian `mount` package. An isolated
candidate without it passed the container renderer tests. Comparing that
candidate's installed packages against the earlier scan leaves 49 matching
high-severity rows; this comparison is not a new scan. The tested candidate,
`sha256:6fe593f6ae18321a75f968c5d927c9da0aa42d90f87f49482607aa37daf42855`,
was deployed locally; an authenticated request then rendered a PNG. Debian
lists the remaining Trixie findings as unresolved, with security updates
deferred or postponed. Recheck Debian advisories, update the pinned base when
fixes become available, then rebuild and scan the exact image.

The hash-verified Python wheels were inspected for license metadata and bundled
notices. Mermaidx includes notices and license texts for its bundled Mermaid
assets, including EPL-2.0 elkjs; webencodings and QuickJS notices are supplied
separately in the image. In the previously inspected image, all seven
installed distributions have license files either in their wheel metadata or
the separately supplied notices. Mermaidx's notice names its bundled Mermaid,
ELK, parser, other JavaScript and DejaVu font components; their license files
are present. The deployed candidate has 86 installed Debian packages, each
with a standard copyright file.

These are technical inventory checks, not a complete redistribution compliance
review of Debian packages or all transitive native and JavaScript components.
Verify applicable notices and corresponding source or other permitted compliance
materials before distributing the image.

No privileged or unsandboxed renderer fallback is provided.
