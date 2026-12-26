import { cp, mkdir, readFile, readdir, writeFile } from 'node:fs/promises'

const source = await readFile('slides.md', 'utf8')
const escaped = source.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
await mkdir('site', { recursive: true })
const videoFiles = new Set([
  'demo.html', 'search-modes-demo.webm', 'mcp-search-demo.webm', 'streamlit/record-search-modes.js',
  'mcp-vscode-demo.webm', 'ollama-vscode.webm',
  'mcp/run-mcp-showcase.py', 'mcp/record-mcp-demo.mjs', 'mcp-showcase.md',
  'mcp/browser/mcp-browser-demo.html', 'mcp/browser/mcp-browser-demo.css', 'mcp/browser/mcp-browser-demo.js',
  'mcp/vscode/vscode-window-share.html', 'mcp/vscode/record-vscode-window-share.js',
  'mcp/vscode/record-vscode-external.mjs', 'vscode-window-share.md',
])
async function validateVideoDirectory(directory: string, prefix = ''): Promise<void> {
  for (const item of await readdir(directory, { withFileTypes: true })) {
    const relative = `${prefix}${item.name}`
    if (item.isDirectory() && [...videoFiles].some(file => file.startsWith(`${relative}/`))) {
      await validateVideoDirectory(`${directory}/${item.name}`, `${relative}/`)
    } else if (!item.isFile() || !videoFiles.has(relative)) {
      throw new Error(`Unexpected item in site/videos: ${relative}; inspect it before removing.`)
    }
  }
}
const outputFiles = new Set([
  'index.html', 'presentation.js', 'reveal.css', 'reveal.js', 'markdown.js', 'theme.css',
  'presentation.css', 'rag-flow.svg', 'agent-model-harness-flow.svg', 'agent-harness-repository-free-answer-flow.svg',
  'docker-compose.svg', 'compose-frontend-ingress.svg',
  'compose-backend-infrastructure.svg', 'mcp-flow.svg',
  'vscode-ollama-integration.svg', 'ui-desktop.png', 'landing-page.png', 'avalonia-ui-desktop.png',
  'mcp-flow.html', 'compose-flow.html',
  'videos',
  'REVEAL-LICENSE.txt', 'SOURCE-SANS-PRO-LICENSE.txt', 'THIRD-PARTY-NOTICES.txt',
])
for (const item of await readdir('site', { withFileTypes: true })) {
  if (item.name === 'videos' && item.isDirectory()) {
    await validateVideoDirectory('site/videos')
    continue
  }
  if (!item.isFile() || !outputFiles.has(item.name)) {
    throw new Error(`Unexpected item in site: ${item.name}; inspect it before removing.`)
  }
}
await cp('node_modules/reveal.js/dist/reveal.css', 'site/reveal.css')
await cp('node_modules/reveal.js/dist/reveal.js', 'site/reveal.js')
await cp('node_modules/reveal.js/dist/plugin/markdown.js', 'site/markdown.js')
await cp('node_modules/reveal.js/dist/theme/black.css', 'site/theme.css')
await cp('presentation.css', 'site/presentation.css')
await cp('../../docs/diagrams/architecture/rag-flow.svg', 'site/rag-flow.svg')
await cp('../../docs/diagrams/agents/application/agent-harness-repository-search-answer-flow.svg', 'site/agent-model-harness-flow.svg')
await cp('../../docs/diagrams/agents/application/agent-harness-repository-free-answer-flow.svg', 'site/agent-harness-repository-free-answer-flow.svg')
await cp('../../docs/diagrams/architecture/docker-compose.svg', 'site/docker-compose.svg')
await cp('../../docs/diagrams/architecture/compose-frontend-ingress.svg', 'site/compose-frontend-ingress.svg')
await cp('../../docs/diagrams/architecture/compose-backend-infrastructure.svg', 'site/compose-backend-infrastructure.svg')
await cp('../../docs/diagrams/integrations/mcp-flow.svg', 'site/mcp-flow.svg')
await cp('../../docs/diagrams/integrations/vscode-ollama-integration.svg', 'site/vscode-ollama-integration.svg')
await cp('../../docs/screenshots/streamlit/ui-desktop.png', 'site/ui-desktop.png')
await cp('../../docs/screenshots/landing-page.png', 'site/landing-page.png')
await cp('../../docs/screenshots/avalonia/ui-desktop.png', 'site/avalonia-ui-desktop.png')
await cp('mcp-flow.html', 'site/mcp-flow.html')
await cp('compose-flow.html', 'site/compose-flow.html')
await mkdir('site/videos', { recursive: true })
for (const video of videoFiles) {
  const parent = video.slice(0, video.lastIndexOf('/'))
  if (video.includes('/')) await mkdir(`site/videos/${parent}`, { recursive: true })
  await cp(`../../docs/videos/${video}`, `site/videos/${video}`)
}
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
  <title>Git Repository local AI and RAG Assistant with MCP and Agent Harness</title>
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
