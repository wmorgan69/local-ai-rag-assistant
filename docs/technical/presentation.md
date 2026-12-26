# Presentation Technical Guide

The `apps/presentation` directory contains the Reveal.js presentation that
explains the local RAG assistant. It is built as static HTML and can be deployed
through GitHub Pages.

## Source layout

| Path | Purpose |
|---|---|
| [slides.md](../../apps/presentation/slides.md) | Markdown slide content |
| [preview.sh](../../apps/presentation/preview.sh) | Builds and serves the local presentation |
| [src/build-slides.ts](../../apps/presentation/src/build-slides.ts) | Builds `site/index.html` and copies local assets |
| [src/presentation.ts](../../apps/presentation/src/presentation.ts) | Initializes Reveal.js with Markdown and hash navigation |
| [package.json](../../apps/presentation/package.json) | npm scripts and pinned presentation dependencies |
| [tsconfig.json](../../apps/presentation/tsconfig.json) | Strict TypeScript build settings |
| [tests/site.test.mjs](../../apps/presentation/tests/site.test.mjs) | Generated-site and build-safety tests |
| [mcp-flow.html](../../apps/presentation/mcp-flow.html) | Responsive, text-equivalent MCP flow overview for narrow screens |
| [compose-flow.html](../../apps/presentation/compose-flow.html) | Text descriptions of the frontend and backend Compose diagrams |
| [docs/videos/mcp/record-mcp-demo.mjs](../videos/mcp/record-mcp-demo.mjs) | Select browser, real VS Code window-share, or both recording paths |
| [docs/videos/mcp/browser/](../videos/mcp/browser/) | Automated dedicated MCP browser client; not VS Code footage |
| [docs/videos/mcp/vscode/](../videos/mcp/vscode/) | User-approved real VS Code window-share preview and capture code |
| [docs/videos/streamlit/](../videos/streamlit/) | Streamlit search-modes recording code |
| [docs/diagrams/](../diagrams/) | Shared RAG, Compose, MCP and VS Code Ollama flow diagrams |
| [docs/screenshots/streamlit/](../screenshots/streamlit/) | Streamlit desktop UI and question-panel screenshots |
| [docs/screenshots/](../screenshots/) | Landing page and Avalonia desktop screenshots |
| `site/` | Generated presentation output (not committed) |

Generated TypeScript output is written to `dist/`, and the final web assets are
copied or generated in `site/`.

## Build process

Run the following commands from `apps/presentation`:

```powershell
npm ci
npm run slides
```

For a one-command local preview, run `bash apps/presentation/preview.sh` from
the repository root. It builds the slides, then serves `site/` on
`http://127.0.0.1:8000/`; pass a port argument if 8000 is occupied. Open the
printed URL in a browser and press Ctrl+C to stop the server. The script does
not install dependencies or expose the preview beyond the local machine.

The process:

1. TypeScript compiles `src/**/*.ts` into `dist/`.
2. `dist/build-slides.js` reads `slides.md`.
3. Markdown special characters are escaped.
4. Reveal.js CSS and scripts are copied locally.
5. Third-party licenses and notices are copied beside the site.
6. `dist/presentation.js` initializes Reveal.js.
7. `site/index.html` is generated.

The horizontal slide separator is `---` on its own line; `--` separates
vertical slides.

The startup slide directs users to `deploy/docker-dev-start.sh`. That helper
ensures the configured Ollama models are installed, so the presentation has no
separate model-pull step.

## Runtime behavior

The generated page initializes Reveal.js with its Markdown plugin and hash
navigation enabled. That makes each slide addressable by URL and provides
horizontal navigation plus vertically nested slides.

Every image in a slide is wrapped in an accessible button at runtime. Selecting
one opens a native modal image viewer with:

- a 100 percent initial zoom;
- zoom controls bounded between 100 percent and 400 percent;
- keyboard focus support and a visible close control;
- fit-to-viewport sizing before zoom;
- scrollable panning at enlarged sizes;
- a reset to 100 percent when the viewer is reopened;
- an explicit error state if the image cannot load.

The viewer suppresses Reveal keyboard handling while it is open. It does not
perform network requests or execute content from slide images.

## Slide authoring and asset contract

Add authored slide content to `slides.md`. Use one Markdown section per slide;
use `---` for horizontal transitions and `--` for vertical sections. Markdown
links and HTML are escaped during the build, while Reveal's Markdown rendering
remains responsible for normal slide formatting.

Images and diagrams copied into `site/` must be local files referenced by
relative names. The build currently publishes this set:

- `ui-desktop.png`
- `landing-page.png`
- `avalonia-ui-desktop.png`
- `rag-flow.svg`
- `agent-model-harness-flow.svg`
- `agent-harness-repository-free-answer-flow.svg` (repository-free Agent)
- `docker-compose.svg`
- `compose-frontend-ingress.svg`
- `compose-backend-infrastructure.svg`
- `mcp-flow.svg`
- `vscode-ollama-integration.svg`
- `mcp-flow.html`
- `compose-flow.html`
- `presentation.css`

The diagram sources are grouped by subject in
[docs/diagrams/](../diagrams/README.md). The landing page screenshot lives in
[docs/screenshots/](../screenshots/). The Streamlit and Avalonia screenshots
live in their respective subdirectories. The build publishes the Streamlit
desktop and Avalonia desktop captures as `ui-desktop.png` and
`avalonia-ui-desktop.png` to avoid a filename collision. `ui-mobile.png` and
`ui-question-panel.png` remain documentation-only; the question-panel image is
not included in the current site output. Add an asset to both the output
allowlist and copy step before referencing it in a slide. Slide image
references and published asset URLs remain local.
`presentation.css` remains in `apps/presentation`.
The Streamlit desktop screenshot shows the current conversation-first UI and a
locally saved synthetic example. Its answer and source excerpt are illustrative,
not a live-model result; the question-panel screenshot is a crop of the empty
composer. Neither screenshot is an MCP client. The Avalonia screenshot is a
user-provided capture of the running UI, not a model answer or proof of feature
parity. The container display uses noVNC; mobile and screen-reader access are
unverified.
The Compose presentation uses separate frontend/ingress and backend/
infrastructure slides; the combined Compose diagram remains available as a
local asset. Each slide links to a text description of its topology.

The build's output allowlist prevents an old or unexpected file under `site/`
from being silently removed or deployed. Add a new generated asset to both
`outputFiles` and the corresponding copy step in `build-slides.ts`; otherwise
the build or safety tests will report the mismatch. New remote resources are not
permitted in the generated HTML or theme.

## Local assets

The generated site does not depend on remote CSS or JavaScript URLs. Its assets
include:

- `reveal.css`
- `reveal.js`
- `markdown.js`
- `theme.css`
- `presentation.js`
- Third-party licenses and notices

This keeps preview and deployment independent of external presentation
resources.

## Safety checks

Before writing output, `build-slides.ts` checks that every existing item in
`site/` is an expected generated file. Unexpected files cause the build to fail
instead of deleting or publishing them.

The test suite verifies:

- The title and an example question are present.
- The startup instructions describe automatic model setup and omit the former
  standalone model-pull slide.
- No remote `src` or `href` resource is emitted.
- Local assets can be read.
- The theme does not import remote styles.
- License and third-party notice content is present.
- Reveal.js initializes hash navigation.
- Unexpected site files are not deleted.
- Slide images can open the modal viewer, zoom within bounds and reset on close.
- Viewer image errors are surfaced and zoom controls are disabled when needed.

Run the presentation checks with:

```powershell
cd apps\presentation
npm ci
node node_modules/playwright/cli.js install chromium
npm run slides
npm test
```

`npm run slides` is both the build and local packaging check. `npm test` requires
a built `site/` directory because it reads the generated HTML and assets.
Browser demo tests also launch Chromium. The pinned Playwright CLI installs
its matching browser; Linux CI uses `install --with-deps chromium` to include
the system libraries.

## Publishing

GitHub Pages should be configured to use GitHub Actions. The presentation build packages the video demo page,
[search modes demo](../videos/search-modes-demo.webm), MCP SDK runner, and
user-controlled VS Code window-share preview and recording script into
`site/videos`. The Pages workflow verifies those assets before uploading the
static artifact. Local builds therefore provide the same relative links as the
published site. The MCP runner is downloadable source that must be run from a
project checkout; it rehearses "What UI frameworks are used?" against the running
app's approved public repository and index read-only and can generate matching
VS Code configuration. It does not create video, copy repositories or build
indexes. The window-share page and script
do not establish that VS Code or Integrated Browser recording works; no MCP
video is published unless a real client recording is made and reviewed.

Generation code is grouped under `docs/videos/mcp` (with `browser` and `vscode`
subfolders) and `docs/videos/streamlit`. Reviewed WebM files remain at the root,
beside `demo.html`. The build preserves those relative paths and rejects
unexpected files even inside the allowed subdirectories. After a layout change,
old flat generated copies may cause that check to fail: inspect and remove only
the obsolete generated copies, not source files or recordings.
The [MCP recording guide](../videos/mcp-showcase.md) documents the shared entry
point and its automation boundary: browser question entry and tool expansion
are automatic; real VS Code interaction and sharing approvals remain manual.
Browser assets require the local runner's in-process MCP bridge; opening their
HTML from Pages or the filesystem does not connect to the live index.

Index data, repository source text, model caches, credentials and private
runtime configuration must not be placed in this directory or included in the
Pages artifact.
