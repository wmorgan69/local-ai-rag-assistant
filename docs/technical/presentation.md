# Presentation Technical Guide

The `src/presentation` directory contains the Reveal.js presentation that
explains the local RAG assistant. It is built as static HTML and can be deployed
through GitHub Pages.

## Source layout

| Path | Purpose |
|---|---|
| [slides.md](../../src/presentation/slides.md) | Markdown slide content |
| [src/build-slides.ts](../../src/presentation/src/build-slides.ts) | Builds `site/index.html` and copies local assets |
| [src/presentation.ts](../../src/presentation/src/presentation.ts) | Initializes Reveal.js with Markdown and hash navigation |
| [package.json](../../src/presentation/package.json) | npm scripts and pinned presentation dependencies |
| [tsconfig.json](../../src/presentation/tsconfig.json) | Strict TypeScript build settings |
| [tests/site.test.mjs](../../src/presentation/tests/site.test.mjs) | Generated-site and build-safety tests |
| [docs/diagrams/](../diagrams/) | Shared RAG and Compose diagrams |
| [docs/screenshots/](../screenshots/) | Desktop UI and question-panel screenshots |
| `site/` | Generated presentation output (not committed) |

Generated TypeScript output is written to `dist/`, and the final web assets are
copied or generated in `site/`.

## Build process

Run the following commands from `src/presentation`:

```powershell
npm ci
npm run slides
```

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
- `ui-question-panel.png`
- `rag-flow.svg`
- `docker-compose.svg`
- `presentation.css`

The sources for `rag-flow.svg` and `docker-compose.svg` live in
[docs/diagrams/](../diagrams/). The UI screenshots, `ui-desktop.png` and
`ui-question-panel.png`, live in [docs/screenshots/](../screenshots/).
The build copies these assets into `site/` under the same filenames, so slide
image references and published asset URLs are unchanged. `presentation.css`
remains in `src/presentation`.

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
cd src\presentation
npm ci
npm run slides
npm test
```

`npm run slides` is both the build and local packaging check. `npm test` requires
a built `site/` directory because it reads the generated HTML and assets.

## Publishing

GitHub Pages should be configured to use GitHub Actions. The repository workflow
builds and tests this presentation, then copies the tracked
[search modes demo](../videos/search-modes-demo.webm) into the deployment
artifact at `videos/search-modes-demo.webm`. This copy is made only in the
workflow, so local presentation builds do not include the video. The workflow
uses Node.js 22, runs `npm ci`, `npm run slides`, and `npm test`, then uploads
`src/presentation/site` as a static artifact.

Index data, repository source text, model caches, credentials and private
runtime configuration must not be placed in this directory or included in the
Pages artifact.
