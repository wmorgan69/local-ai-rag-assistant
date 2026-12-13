import { cp, mkdir, readFile, readdir, writeFile } from 'node:fs/promises'

const source = await readFile('slides.md', 'utf8')
const escaped = source.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
await mkdir('site', { recursive: true })
const outputFiles = new Set([
  'index.html', 'presentation.js', 'reveal.css', 'reveal.js', 'markdown.js', 'theme.css',
  'presentation.css', 'rag-flow.svg', 'docker-compose.svg', 'ui-desktop.png', 'ui-question-panel.png',
  'REVEAL-LICENSE.txt', 'SOURCE-SANS-PRO-LICENSE.txt', 'THIRD-PARTY-NOTICES.txt',
])
for (const item of await readdir('site', { withFileTypes: true })) {
  if (!item.isFile() || !outputFiles.has(item.name)) {
    throw new Error(`Unexpected item in src/presentation/site: ${item.name}; inspect it before removing.`)
  }
}
await cp('node_modules/reveal.js/dist/reveal.css', 'site/reveal.css')
await cp('node_modules/reveal.js/dist/reveal.js', 'site/reveal.js')
await cp('node_modules/reveal.js/dist/plugin/markdown.js', 'site/markdown.js')
await cp('node_modules/reveal.js/dist/theme/black.css', 'site/theme.css')
await cp('presentation.css', 'site/presentation.css')
await cp('../../docs/diagrams/rag-flow.svg', 'site/rag-flow.svg')
await cp('../../docs/diagrams/docker-compose.svg', 'site/docker-compose.svg')
await cp('../../docs/screenshots/ui-desktop.png', 'site/ui-desktop.png')
await cp('../../docs/screenshots/ui-question-panel.png', 'site/ui-question-panel.png')
await cp('node_modules/reveal.js/LICENSE', 'site/REVEAL-LICENSE.txt')
await cp('node_modules/reveal.js/css/theme/fonts/source-sans-pro/LICENSE', 'site/SOURCE-SANS-PRO-LICENSE.txt')
await cp('THIRD-PARTY-NOTICES.txt', 'site/THIRD-PARTY-NOTICES.txt')
await cp('dist/presentation.js', 'site/presentation.js')
await writeFile(
  'site/index.html',
  `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Git Repository local AI and RAG Assistant</title>
  <link rel="stylesheet" href="reveal.css">
  <link rel="stylesheet" href="theme.css">
  <link rel="stylesheet" href="presentation.css">
</head>
<body>
  <div class="reveal"><div class="slides">
    <section data-markdown data-separator="^---\\s*$" data-separator-vertical="^--\\s*$"><textarea data-template>
${escaped}
    </textarea></section>
  </div></div>
  <dialog class="image-viewer" aria-label="Slide image viewer">
    <div class="image-viewer__toolbar">
      <button type="button" data-zoom-out aria-label="Zoom out">−</button>
      <output aria-live="polite">100%</output>
      <button type="button" data-zoom-in aria-label="Zoom in">+</button>
      <button type="button" data-close>Close</button>
    </div>
    <p class="image-viewer__error" role="alert" hidden>Unable to load the image.</p>
    <div class="image-viewer__viewport" role="region" tabindex="0" aria-label="Zoomed image; scroll to pan">
      <img alt="">
    </div>
  </dialog>
  <script src="reveal.js"></script>
  <script src="markdown.js"></script>
  <script src="presentation.js"></script>
</body>
</html>
`,
)
