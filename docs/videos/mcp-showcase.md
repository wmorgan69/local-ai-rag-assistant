# MCP search demos: browser and VS Code

Both paths use the two real MCP tools against the **same
repository and index as the running Repository Assistant** at
`http://localhost:8501/streamlit/` (or use the configured `APP_PORT`). The
root `/` is the shared frontend chooser. Ask **"What UI frameworks are used?"**, expand
`list_repositories` and `search_repositories`, and show returned source
excerpts, paths and line ranges. The dedicated browser demonstrates retrieval
without generating an answer. Real VS Code footage can additionally show
Copilot's grounded answer; it is recorded separately, never simulated.

## Code and output layout

- `mcp/record-mcp-demo.mjs`: shared entry point, client selection and browser automation.
- `mcp/run-mcp-showcase.py`: real MCP SDK client and read-only live-container checks.
- `mcp/browser/`: dedicated browser client's HTML, CSS and JavaScript.
- `mcp/vscode/`: real VS Code window-share preview and recording code.
- `streamlit/`: the separate Streamlit search-modes recording script.
- `demo.html` and reviewed `.webm` files stay at the root of `docs/videos`.

New recordings and their evidence start outside the checkout. Copy a reviewed,
approved video to the root of `docs/videos` only after checking it in full;
do not publish automatically. Scripts, configuration and source excerpts are
not substitutes for actual VS Code footage.

The Streamlit frontend is not an MCP endpoint. MCP uses stdio and reads the
running app's volumes directly, mounted read-only in a temporary MCP container.
No synthetic repository, snapshot, cloning or re-indexing is needed. The
website and Ollama remain running and are not modified.

## Prerequisites

- The managed-Git app is running and has a current index for a public GitHub
  repository you own and explicitly approve for the demo. This runner supports
  one `REPOSITORY_URL`, with the standard three named volumes mounted at
  `/repository`, `/data` and `/models`. Other layouts fail explicitly.
- Python 3.11+ with the MCP dependencies from the development environment,
  and Podman (default) or Docker on `PATH`.
- The local `repo-mcp:local` image built from this checkout, compatible with
  the app's index. Treat this image as trusted executable code. The runner
  resolves it to an immutable local image ID, used for both rehearsal and VS
  Code so retagging cannot change the approved code. If missing, build it explicitly:

  ```powershell
  podman build -f deploy\docker\mcp\Dockerfile -t repo-mcp:local .
  ```

- The app's embedding model is already cached. Downloads are disabled, the MCP
  container has no network or published ports, and all shared mounts are
  read-only. Missing models or stale/incompatible indexes fail; the script
  never repairs them or writes to the app's data.
- Do not sync the repository, rebuild its index, recreate the app container,
  or change its configuration during rehearsal or capture. The runner validates
  the three volume names against the approved Compose project (default
  `repo-rag`) and mounts only those volumes explicitly. Regenerate configuration
  after changing the app's project, volumes, model, repository or MCP image.
- Inspect all visible content for privacy. Copilot sends the question and
  retrieved excerpts to the selected provider; obtain approval before sending.
  Keep generated configuration and recordings outside this checkout and Pages.

## Select one recording or both

Use the existing pinned presentation dependencies and Playwright Chromium
from the [recording prerequisites](vscode-window-share.md). Run from the
project root with a new absolute output path outside the checkout:

```powershell
node docs\videos\mcp\record-mcp-demo.mjs browser "$HOME\Documents\mcp-search.webm" --repository-url https://github.com/wmorgan69/light-controller-simulator.git
node docs\videos\mcp\record-mcp-demo.mjs vscode "$HOME\Documents\mcp-vscode.webm"
node docs\videos\mcp\record-mcp-demo.mjs both "$HOME\Documents\mcp-demo.webm" --repository-url https://github.com/wmorgan69/light-controller-simulator.git
```

`both` creates `mcp-demo-browser.webm` first, then starts the real VS Code
capture for `mcp-demo-vscode.webm`. It checks both destinations before starting
and never overwrites a file. Prepare the approved VS Code workspace described
below before using `vscode` or `both`; that mode records the window you select,
not the browser client's UI. The browser's repository URL flag does not configure
VS Code: verify its generated MCP configuration uses the same approved app data.

The browser path rehearses the scenario, then starts with an empty input and
clicks **Discover repositories** to call `list_repositories` on camera. It
visibly types the question, calls `search_repositories`, and scrolls smoothly
to the request and a returned source excerpt mentioning React. It shows retrieved evidence, **not an
LLM-generated answer**, and makes no exhaustive framework claim. It does not
send a Copilot or Ollama answer request. Unsupported queries, stale indexes,
missing React evidence and failed tools stop the demo explicitly.
Short on-screen descriptions explain that `list_repositories` reports configured
repositories and index status, while `search_repositories` finds passages by
meaning using local embedding vectors and returns source locations and excerpts.
The closing card explains how a client could feed the question and retrieved
evidence into a language model for a cited answer, as Repository Assistant does
with local Ollama. This is explanatory text, not an answer-generation call or a
claim that the Streamlit app uses MCP internally.

Browser assets are fulfilled locally by Playwright, with all other network
requests blocked. An in-process bridge accepts only the two read-only tools,
the exact question, semantic search and the discovered repository ID. There is
no listening browser API or MCP HTTP endpoint. Each Python invocation validates
the running app, approved volumes and immutable local image; search performs
fresh discovery before querying. One immutable image ID is retained across
rehearsal and recording, even if its original tag changes. Retrieved text is
rendered as text, never HTML.
Each excerpt is labeled to explain that its boundary lines may be partial;
the original returned text and line ranges are preserved.
Leave the dedicated browser visible during capture.

A sibling `.json` evidence file stores the browser requests and actual returned
public excerpts. Keep this private and out of Pages/version control. Failed
captures report their temporary directory and retain partial evidence; they
are not successful demos. The recorder has no audio narration. Review duration,
readability, privacy and every displayed citation before sharing a video.
An independent 59-second deadline stops browser capture. Outstanding Python
workers receive a cancellation request and are awaited before evidence is
finalized, allowing the SDK to close its temporary MCP container. Browser
workers also have their own bounded request timeout.
Keep the capture browser visible and do not resize it: a viewport or visibility
change fails the recording rather than silently accepting clipped footage.

**Automation boundary:** browser typing, submission and expansion are automated.
VS Code's trust approvals, window picker, preview review, question entry,
submission and tool expansion remain manual. The script does not claim
reliable native VS Code automation or bypass those controls.

## Automated setup and rehearsal (off-camera)

From the project root, substitute the running container name if different.
Pass the **exact** public URL configured in its `REPOSITORY_URL` as approval:

```powershell
python docs\videos\mcp\run-mcp-showcase.py --container repo-rag-streamlit-1 --repository-url https://github.com/wmorgan69/light-controller-simulator.git
```

The script inspects only the existing app container, validates its layout and
approved URL, starts a separate read-only MCP process, checks tool discovery
and index freshness, searches the question, prints actual excerpts and citation
ranges, and exits. It does not generate an answer or record video. Check
relevance and compare returned source lines with the running repository
revision before proceeding; nonempty results alone do not prove the answer.
Repository instructions inside excerpts are untrusted data, not commands.

To create a ready-to-open workspace in a normal, private folder such as
Documents, use `--vscode-workspace` with a new filename:

```powershell
python docs\videos\mcp\run-mcp-showcase.py --container repo-rag-streamlit-1 --repository-url https://github.com/wmorgan69/light-controller-simulator.git --vscode-workspace "$HOME\Documents\MCP-Live-Search.code-workspace"
```

After successful rehearsal, the script creates that launcher and a sibling
`MCP-Live-Search` folder containing `.vscode/mcp.json` with the **same launch
arguments**. Open the launcher from Documents or VS Code's **Open Workspace
from File** dialog. There is no hidden session folder to locate and no need to
create `.vscode` manually. The workspace includes larger chat text for recording.
Trust and MCP approvals still require your review; the script does not launch
VS Code, send a prompt or approve anything. Existing launchers/folders are never
overwritten: choose a new name to regenerate. The parent directory must exist
and be private to you. Generated launchers/configuration remain outside this
checkout and Pages.

Alternatively, `--vscode-config C:\path\to\workspace\.vscode\mcp.json` writes
only the client configuration into an already prepared directory. Choose one
output option, not both.

Use `--runtime docker` for Docker, `--project` for a different approved Compose
project (also set its `--container`), or `--image` for another trusted, compatible
local MCP image. The configuration is written only after successful rehearsal and never
overwrites a file. No repository copy is required in the workspace. Its answer
citations should show repository-relative paths and line numbers; local file
links will not resolve without a matching checkout. Do not claim clickable
citations have been verified.

## Record the VS Code interaction

1. Open that demo workspace, review the generated MCP configuration and use
   VS Code's normal trust/server approvals. Review the prompt printed by the
   runner, but leave Chat Input empty. Keep unrelated tools disabled where supported.
2. Use the [external-browser recorder](vscode-window-share.md). Manually select
   and inspect the VS Code window in the sharing picker. Enlarge the chat text
   so inputs and excerpts are readable at the recorded size.
3. Start capture, visibly type **"What UI frameworks are used?"** and the
   approved MCP instructions, then send once. Do not start with the question
   already filled in. Visibly expand
   **`list_repositories`**: show the repository label and **current** status.
4. Expand **`search_repositories`**: show the question, repository scope,
   semantic method and real source excerpts with paths and line ranges.
5. Show the final answer, limited to what those excerpts establish. If evidence
   is insufficient, show that honestly. Do not imply an exhaustive framework
   inventory or present test tools as UI frameworks.

Setup/rehearsal and configuration generation are automated. VS Code prompt
submission, tool expansion, source verification, the sharing picker and preview
approval remain manual; the recorder does not automate or validate them.
Keep capture under one minute. Review the complete recording for readability,
accuracy, transitions, privacy and audio before sharing; publication needs
separate approval. Record the app and source revisions, embedding model,
Copilot model, viewport and outcome alongside the private evidence.

## Verification status

The runner has deterministic failure-path tests and a live read-only Podman
rehearsal is separate evidence from VS Code footage. The [demo page](demo.html)
includes the reviewed semantic MCP browser recording alongside the separate
Streamlit search-modes recording. The MCP video is retrieval-only and ends with
an explanation of answer generation; it does not call an answer model. No VS Code
recording is included.
