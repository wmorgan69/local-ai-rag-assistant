# Local Ollama in VS Code recording

## Scope and preflight

- Use the Node.js, pinned Playwright dependencies and Chromium prerequisites in
  the [window-share recording guide](../vscode-window-share.md).
- Record only a dedicated VS Code window and a synthetic workspace outside the
  repository containing only `demo.txt`; create one with the commands below.
- Never share the main project window, desktop, credentials, private source,
  unrelated tabs or notifications. Do not capture audio.
- Follow the [VS Code Ollama guide](../../how-to-guide/vscode-ollama.md) and
  verify the localhost-only endpoint, model availability and app health before
  capture. Use an already-installed `mimo-v2.6:9b`; do not download models or switch
  an existing assistant conversation's model for the demo.
- For a genuine first-install recording, leave the official `Ollama.ollama`
  extension uninstalled until capture. Do not stage a reinstall as a first install.
- Native window sharing requires the user to select the window manually and
  confirm the actual preview. The recorder does not bypass that permission.

The [recorder](record-ollama-vscode.mjs) opens the browser preview and captures the
selected window. It does not prepare VS Code, install extensions, select models
or send prompts; perform those actions manually or through separately approved
desktop automation. Its `combined` mode provides a single 180-second capture
for opening the synthetic workspace, extension installation, local chat and
the read-only tool test. It does not automate those VS Code actions.

Run the following PowerShell commands from the repository root. Keep the output
directory private and outside the repository; the recorder requires an absolute
new `.webm` path and refuses to overwrite an existing output:

```powershell
$recordings = Join-Path $env:TEMP ('vs-ollama-' + [guid]::NewGuid().ToString('N'))
$workspace = Join-Path $recordings 'ollama-demo-workspace'
New-Item -ItemType Directory -Path $workspace -ErrorAction Stop | Out-Null
Set-Content -LiteralPath (Join-Path $workspace 'demo.txt') -Encoding ascii `
  -Value 'Local Ollama read-only test marker: BLUE-LANTERN-42.'
```

Open only `$workspace` in the dedicated VS Code window, not this repository.

## Clip 1: genuine first installation (55 seconds)

Expected: official verified-publisher Ollama extension changes from Install to
its installed state.

1. Prepare the dedicated VS Code window's Extensions view with
   `@id:Ollama.ollama`; show the verified publisher and version.
2. Start the recorder:

   ```powershell
   node docs\videos\vs-ollama\record-ollama-vscode.mjs install (Join-Path $recordings 'install.webm')
   ```

3. In the recorder, choose **Start window sharing**, manually select only
   the dedicated VS Code window, inspect the preview and check the review box.
4. When both sides are ready, start the 55-second recording.
5. Hold the official listing briefly, click Install once, and retain the real
   loading and completion states. Do not hide warnings or failure.
6. Show the installed state; let the recorder finalize. Do not close its browser
   early or minimize the preview.

Full installation cannot be rehearsed without consuming the first installation;
rehearse navigation and the consent/capture workflow instead. Retain any failed
take and report its outcome honestly.

## Combined clip: workspace, install, chat and read-only tool (180 seconds)

Use only after the synthetic workspace and local model are ready. If the
extension has not yet been installed, perform its first installation during
this take. The combined mode does not stage VS Code or automate the actions.

```powershell
node docs\videos\vs-ollama\record-ollama-vscode.mjs combined (Join-Path $recordings 'combined.webm')
```

Select the dedicated VS Code window at the Welcome page. After the recorder
starts, open the recent `ollama-demo-workspace`, show the extension installation
if needed, then select the local model and send the approved chat and
read-only-tool prompts. Do not use a cloud model or conceal errors. If the real
workflow cannot fit in 180 seconds, use the separate clips instead of speeding
up or cutting the take.

## Setup and rehearsal between clips

1. Use the official provider's actual settings and refresh/diagnostic commands.
2. If required, enable the documented user-level BYOK setting. Do not change
   the current project conversation or select Auto/cloud fallback.
3. Select `mimo-v2.6:9b` from Ollama in a new local chat.
4. Obtain approval for each exact test message before sending it.
5. Rehearse a synthetic chat and the read-only fixture test. Verify real local
   provider behavior; metadata alone does not establish client compatibility.
6. Open a fresh chat for capture. If generation is slow, use separate chat and
   tool clips rather than cutting out failures or implying a faster result.

## Clip 2: local chat (up to 90 seconds)

Test message:

> show me helloworld in html in this chat

1. Start the recorder:

   ```powershell
   node docs\videos\vs-ollama\record-ollama-vscode.mjs chat (Join-Path $recordings 'chat.webm')
   ```

2. Repeat the manual window selection and content review.
3. Show the actual Ollama model selection.
4. Enter and send the approved prompt visibly.
5. Show the real response and selected model. Retain any failure or unexpected
   output, and do not claim a pass unless the expected response is observed.

## Optional clip 3: harmless read-only tool (up to 90 seconds)

Suggested message, subject to approval:

> Use only a read-only file-reading tool to read demo.txt in this synthetic
> workspace and report its marker. Do not run a shell, edit files, browse, or
> contact another service. If the read-only tool is unavailable, stop and say so.

1. Start the recorder:

   ```powershell
   node docs\videos\vs-ollama\record-ollama-vscode.mjs tool (Join-Path $recordings 'tool.webm')
   ```

2. Repeat the manual window selection and content review.
3. Show `mimo-v2.6:9b`, visibly submit the approved prompt, then expand the actual
   file-read tool result.
4. Expected marker: `BLUE-LANTERN-42`. A correct guess without an actual tool
   call does not pass.
5. Stop on a shell command, edit, cloud fallback or unsupported tool. Record and
   report limitations rather than staging a successful result.

## Review and handoff

- Review every take in full for readable text, duration, loading states,
  transitions, visible data and actual outcome. Confirm there is no audio.
- Preserve failed/partial takes. Sampling frames alone is not a full review.
- Record application/extension/model versions and repository revision.
- These are private drafts saved to the specified output paths outside the repository.
  Do not publish, commit or replace existing approved media without permission.
- A recording supplements automated tests; it does not prove complete security
  or general model/client compatibility.
