# Avalonia frontend dependency lock

The application targets `net11.0` and includes `linux-x64` in its NuGet
dependency lock. The default build is framework-dependent; the desktop image
must explicitly request a self-contained Linux publish. With the .NET 11 SDK,
restore and publish using the same runtime and self-contained setting:

```powershell
dotnet restore apps/dotnet-avalonia/AvaloniaApp/AvaloniaApp.csproj --locked-mode -r linux-x64 -p:SelfContained=true
dotnet publish apps/dotnet-avalonia/AvaloniaApp/AvaloniaApp.csproj -c Release -r linux-x64 --self-contained true --no-restore
```

The project disables implicit host-RID inference; self-contained publishes must
specify the desired RID explicitly, including on Windows.

When intentionally changing package references or supported runtime
identifiers, regenerate both application and test locks, review the complete
diff, and rerun locked restore and publish:

```powershell
dotnet restore apps/dotnet-avalonia/AvaloniaApp.sln --force-evaluate -p:SelfContained=false
```

The NuGet lock records the application package graphs and package content
hashes; it does not pin the SDK, container image, OS packages or .NET runtime
pack. Those require separate immutable-source and security review. Linux
self-contained restore and publish require the corresponding runtime pack.

## Accessibility tests

The solution includes headless Avalonia tests for accessible control names,
keyboard focus order and question-form geometry at desktop and narrow native
window widths. Run them with the rest of the solution:

```powershell
dotnet test apps\dotnet-avalonia\AvaloniaApp.sln --no-restore
```

These tests use synthetic UI state. They do not verify screen-reader behavior,
physical keyboards or native control accessibility through the noVNC canvas.

## Isolated noVNC test

The opt-in browser test was checked on Windows x64 and requires English
Windows OCR, Podman, the pinned Python fixture image named in the test script,
and the presentation's locked Playwright dependencies and Chromium browser.
From the repository root, install the latter when needed:

```powershell
Push-Location apps\presentation
npm ci
npx playwright install chromium
Pop-Location
```

Run the test against a cached `repo-rag-avalonia:local` image with
`node tests\deployment\avalonia-novnc-e2e.cjs`, or build and test the current
source with:

```powershell
node tests\deployment\avalonia-e2e-build.cjs
```

The build is deliberately offline: a cold Podman cache cannot restore NuGet
packages or install OS packages. The test uses synthetic data, unique
containers and networks, and a cookie-protected loopback relay. It attempts
cleanup on normal exit and interrupts; forced termination or a host failure
can leave resources. Inspect the printed owner label before manually removing
any leftovers. An interrupt during the offline build waits for Podman to
finish; a hung build can therefore delay cleanup. Other processes with access
to the test process or Podman resources may still control the shared test
desktop.

The fixture exercises an answer and source, cancellation, cross-client index
updates, session expiry, browser reload, viewport scaling and API reconnect.
Set `RAG_E2E_MERMAID_RETRY_ONLY=1` to exercise a synthetic failed Mermaid preview
followed by a successful retry. It does not cover native screen readers or
real-model quality. It is not currently run in CI.

The desktop requests Mermaid previews through the shared API and retains
selectable original excerpts, diagram source and repository/path/line
attribution when a preview is unavailable. It identifies at most three
complete Mermaid fences from retrieved excerpts per answer; answer text is
never scanned. The browser-free renderer under `apps/mermaidx-renderer` runs as an isolated
service. Dependency advisory triage and redistribution review remain incomplete.
