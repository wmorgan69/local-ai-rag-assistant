import assert from 'node:assert/strict'
import { readFile, unlink, writeFile } from 'node:fs/promises'
import { spawnSync } from 'node:child_process'
import { createRequire } from 'node:module'
import test from 'node:test'
import { runInNewContext } from 'node:vm'
import { chromium } from 'playwright'

test('frontend walkthrough shows landing, Streamlit and Avalonia slides in order', async () => {
  const html = await readFile('site/index.html', 'utf8')
  const slides = html.split(/\r?\n---\s*\r?\n/)
  const landing = slides.findIndex(slide => slide.includes('## Choose a frontend'))
  assert.ok(landing >= 0)
  assert.match(slides[landing], /!\[[^\]]+\]\(landing-page\.png\)/)
  assert.match(slides[landing], /Local users can see and control the shared desktop; loopback is not authentication\./)
  assert.match(slides[landing + 1], /## Streamlit UI\r?\n[\s\S]*!\[[^\]]+\]\(ui-desktop\.png\)/)
  assert.doesNotMatch(slides[landing + 1], /Earlier Streamlit UI screenshot/)
  assert.match(slides[landing + 1], /Web application deployed with Docker and accessed in your browser\./)
  assert.match(slides[landing + 2], /## Avalonia desktop[\s\S]*!\[[^\]]+\]\(avalonia-ui-desktop\.png\)/)
  assert.doesNotMatch(slides[landing + 2], /Illustrative synthetic fixture/)
  assert.match(slides[landing + 2], /Desktop application deployed with Docker and displayed in your browser via noVNC\./)
  assert.match(slides[landing + 2], /Avalonia desktop showing a ready repository/)
  assert.match(slides[landing + 2], /installed but not loaded model/)
  assert.doesNotMatch(slides[landing + 2], /synthetic API fixture/)
  for (const [asset, source] of [
    ['landing-page.png', '../../docs/screenshots/landing-page.png'],
    ['avalonia-ui-desktop.png', '../../docs/screenshots/avalonia/ui-desktop.png'],
  ]) {
    assert.deepEqual(await readFile(`site/${asset}`), await readFile(source))
  }
})

test('composition slides publish separate frontend and backend diagrams', async () => {
  const html = await readFile('site/index.html', 'utf8')
  assert.match(
    html,
    /## Docker composition: frontend and ingress[\s\S]*?!\[[^\]]+\]\(compose-frontend-ingress\.svg\)[\s\S]*?\n---\s*\n\s*## Docker composition: backend and infrastructure[\s\S]*?!\[[^\]]+\]\(compose-backend-infrastructure\.svg\)/,
  )
  assert.match(html, /Full Compose runtime validation remains incomplete\./)
  assert.match(html, /\[Frontend text description\]\(compose-flow\.html#frontend\)/)
  assert.match(html, /\[Backend text description\]\(compose-flow\.html#backend\)/)
  const description = await readFile('site/compose-flow.html', 'utf8')
  assert.match(description, /id="frontend"/)
  assert.match(description, /id="backend"/)
  assert.match(description, /share one desktop session/)
  assert.match(description, /credential/)
  assert.match(description, /runtime validation remains incomplete/i)
  assert.match(description, /mermaid-volume-init/)
  assert.match(description, /mermaidx-renderer/)
  assert.match(description, /mermaid-socket/)
  assert.deepEqual(await readFile('site/compose-flow.html'), await readFile('compose-flow.html'))
  assert.doesNotMatch(description, /(?:src|href)="https?:\/\//)
  for (const asset of ['compose-frontend-ingress.svg', 'compose-backend-infrastructure.svg']) {
    assert.deepEqual(await readFile(`site/${asset}`), await readFile(`../../docs/diagrams/architecture/${asset}`))
  }
  for (const asset of ['compose-backend-infrastructure.svg', 'docker-compose.svg']) {
    const diagram = await readFile(`../../docs/diagrams/architecture/${asset}`, 'utf8')
    for (const component of ['mermaid-volume-init', 'mermaidx-renderer', 'mermaid-socket']) {
      assert.match(diagram, new RegExp(component))
    }
  }
})

test('built site loads local assets and initializes slide navigation', async () => {
  const html = await readFile('site/index.html', 'utf8')
  assert.match(html, /Git Repository local AI and RAG Assistant with MCP and Agent Harness/)
  assert.match(html, /## Learning RAG through a repository explorer/)
  assert.match(html, /I built this project to understand RAG by applying it to Git repository\s+exploration\./)
  assert.match(html, /I'm sharing it as a practical example for others exploring local AI and RAG\./)
  assert.match(html, /\*\*Example repository:\*\* `light-controller-simulator`/)
  assert.match(html, /### Context-driven Agent\s+One bounded harness adapts to the selected context/)
  assert.match(html, /### Multiple UI examples\s+The project demonstrates multiple UIs: Python with Streamlit and C# with Avalonia\./)
  assert.match(html, /## How RAG works/)
  assert.match(html, /## Repository-scoped Agent/)
  assert.match(html, /## Repository-free Agent/)
  assert.match(html, /validates them against the captured\s+repository scope and index snapshot/)
  assert.match(html, /Four tool steps, five decisions and a\s+300-second deadline/)
  assert.match(html, /!\[Agent model harness flow:[^\]]+\]\(agent-model-harness-flow\.svg\)/)
  assert.match(html, /!\[Repository-free Agent harness flow:[^\]]+\]\(agent-harness-repository-free-answer-flow\.svg\)/)
  assert.match(html, /The same Agent harness needs no repository or index in this context/)
  assert.match(html, /Output is model-generated, unverified and not\s+repository-grounded; it remains\s+partial on failure or cancellation/)
  assert.match(html, /Synthetic fixture: the repository, answer and source excerpt are illustrative/)
  assert.match(html, /## Docker composition: frontend and ingress/)
  assert.match(html, /## Read-only MCP retrieval/)
  assert.match(html, /## Optional VS Code Ollama integration/)
  assert.doesNotMatch(html, /MCP limits and privacy|Synchronous filesystem, FAISS and embedding calls/)
  const sectionOrder = [
    html.search(/^## How RAG works\r?$/m),
    html.search(/^## Repository-scoped Agent\r?$/m),
    html.search(/^## Repository-free Agent\r?$/m),
    html.search(/^## Read-only MCP retrieval\r?$/m),
    html.search(/^## Optional VS Code Ollama integration\r?$/m),
  ]
  assert.ok(
    sectionOrder.every((position, index) => position >= 0 && (!index || sectionOrder[index - 1] < position)),
    'RAG, repository-scoped and repository-free Agent flows, MCP, and VS Code Ollama should stay ordered',
  )
  assert.ok(
    html.indexOf('## Configure `.env`') < html.indexOf('## Start the app')
      && html.indexOf('## Start the app') < html.indexOf('## Streamlit UI')
      && html.indexOf('## Streamlit UI') < html.indexOf('## Try it')
      && html.indexOf('## Try it') < html.indexOf('## Building with coding agents')
      && html.indexOf('## Building with coding agents') < html.indexOf('## Limitations and safe use'),
    'remaining setup and walkthrough slides should stay in the intended order',
  )
  assert.match(html, /## Streamlit UI\r?\n/)
  assert.match(html, /## Try it/)
  assert.match(html, /## Building with coding agents/)
  assert.match(html, /\*\*Guidance:\*\* project plans, UX concepts and technical documentation/)
  assert.match(html, /\*\*Implementation:\*\* coding agents assist with scoped changes/)
  assert.match(html, /Human judgment determines which changes are accepted\./)
  assert.doesNotMatch(html, /Streamlit UI: asking a question|Search and repository scope|Querying multiple repositories|Status and timing/)
  assert.doesNotMatch(html, /Actual local capture of the example repository's ready state/)
  assert.match(html, /## Limitations and safe use/)
  assert.match(html, /!\[Streamlit Chat screenshot showing a locally saved synthetic conversation,[^\]]+\]\(ui-desktop\.png\)/)
  assert.match(html, /## Configure `\.env`/)
  assert.match(html, /REPOSITORY_URL=https:\/\/github\.com\/wmorgan69\/light-controller-simulator\.git/)
  assert.match(html, /OLLAMA_MODEL=mimo-v2\.6:9b/)
  assert.match(html, /OLLAMA_MODELS=qwen2\.5-coder,llama3\.1:8b,qwen3\.5:9b-q4_K_M,phi4,qwen3:8b,ministral-3:8b/)
  assert.match(html, /HF_HUB_OFFLINE=0/)
  assert.match(html, /## Start the app[\s\S]*?bash deploy\/docker-dev-start\.sh --git --gpu/)
  assert.match(html, /\nUse a local `REPOSITORY_PATH` instead of `REPOSITORY_URL` for local mode\./)
  assert.match(html, /&lt;!-- \.element: class="startup-command" --&gt;/)
  assert.match(html, /Sync the managed clone first; see `deploy\/readme-docker\.md`\./)
  assert.doesNotMatch(html, /Never put credentials in the slide deck/)
  assert.match(html, /pulls configured models only if they are missing/)
  assert.match(html, /lists models configured in `\.env`/)
  assert.doesNotMatch(html, /ollama pull/)
  assert.match(html, /!\[Implemented architecture: browser to Streamlit, authenticated API to shared core and Ollama; independent MCP adapter also uses shared core\]\(rag-flow\.svg\)/)
  assert.match(html, /!\[Optional host-to-Ollama loopback mapping alongside implemented Streamlit-to-API-to-Ollama flow; host forwarding and deployment are unverified\]\(vscode-ollama-integration\.svg\)/)
  assert.match(html, /Host publishing is\s+private by default/)
  assert.match(html, /`--host-ollama` opts in to `127\.0\.0\.1:11434`/)
  assert.match(html, /VS Code uses installed Ollama, not repository search/)
  assert.match(html, /The browser communicates with Streamlit; the Streamlit app calls the\s+authenticated API\. The API uses the shared core and its private backend\s+connection to Ollama; the independent MCP adapter also uses the shared core\./)
  assert.doesNotMatch(html, /The browser UI calls the authenticated API/)
  assert.match(html, /Verify host\s+forwarding and provider\s+behavior on the target setup/)
  assert.match(
    html,
    /!\[Read-only MCP request flow: the client sends a listed repository ID[\s\S]*?without partial results\.\]\(mcp-flow\.svg\)/,
  )
  const mcpFlowSvg = await readFile('site/mcp-flow.svg', 'utf8')
  assert.match(mcpFlowSvg, /Client may choose to forward text onward\./)
  assert.match(html, /\[Read the mobile-friendly flow summary\]\(mcp-flow\.html\)/)
  assert.match(html, /A client may send excerpts to a remote model; verify its configuration for local-only use\./)
  assert.match(html, /data-separator-vertical=/)
  assert.doesNotMatch(html, /\r?\n--\r?\n/)
  assert.match(html, /bash deploy\/docker-dev-start\.sh --git --gpu/)
  assert.match(html, /enables NVIDIA GPU acceleration; remove `--gpu` for CPU inference/)
  assert.doesNotMatch(html, /Wayne/)
  assert.match(html, /How does Instrumentation receive telemetry\?/)
  assert.doesNotMatch(html, /(?:src|href)="https?:\/\//)

  const assets = [...html.matchAll(/(?:src|href)="([^"]+)"/g)].map((match) => match[1])
  assert.ok(assets.includes('presentation.js'))
  assert.ok(assets.includes('presentation.css'))
  await Promise.all(assets.map((asset) => readFile(`site/${asset}`)))
  const css = await readFile('site/presentation.css', 'utf8')
  const codeSize = css.match(/section pre code\s*\{[^}]*font-size:\s*([\d.]+)em/s)
  const enlargedCodeSize = css.match(/section pre code\.dotenv,\s*\.reveal \.slides section pre\.startup-command code\s*\{[^}]*font-size:\s*([\d.]+)em/s)
  assert.ok(codeSize && enlargedCodeSize && Number(enlargedCodeSize[1]) > Number(codeSize[1]))
  const ragFlow = await readFile('site/rag-flow.svg', 'utf8')
  assert.match(ragFlow, /<title[^>]*>Current implementation architecture/)
  assert.match(ragFlow, /aria-labelledby="title description"/)
  assert.match(ragFlow, /rag_repo\.core/)
  assert.match(ragFlow, /rag_ui/)
  assert.match(ragFlow, /Authenticated HTTP API/)
  assert.match(ragFlow, /rag_repo\.mcp/)
  assert.match(ragFlow, /Streamlit.*API.*core/s)
  const vscodeOllama = await readFile('site/vscode-ollama-integration.svg', 'utf8')
  assert.match(vscodeOllama, /127\.0\.0\.1:11434/)
  assert.match(vscodeOllama, /RAG_API_URL=http:\/\/api:8000/)
  assert.match(vscodeOllama, /Authenticated API/)
  assert.match(vscodeOllama, /provider dependent/)
  assert.match(vscodeOllama, /does not establish Docker Desktop\/Docker Engine deployment/)
  assert.match(vscodeOllama, /network_mode: none/)
  assert.match(vscodeOllama, /Docker Engine 28\.0\.0\+/)
  assert.match(vscodeOllama, /Verify Podman\/VM forwarding/)
  assert.ok((await readFile('site/ui-desktop.png')).length > 0)
  for (const [asset, category] of [
    ['rag-flow.svg', 'architecture'], ['docker-compose.svg', 'architecture'],
    ['mcp-flow.svg', 'integrations'], ['vscode-ollama-integration.svg', 'integrations'],
  ]) {
    assert.deepEqual(await readFile(`site/${asset}`), await readFile(`../../docs/diagrams/${category}/${asset}`))
  }
  assert.deepEqual(
    await readFile('site/agent-model-harness-flow.svg'),
    await readFile('../../docs/diagrams/agents/application/agent-harness-repository-search-answer-flow.svg'),
  )
  assert.deepEqual(
    await readFile('site/agent-harness-repository-free-answer-flow.svg'),
    await readFile('../../docs/diagrams/agents/application/agent-harness-repository-free-answer-flow.svg'),
  )
  const mcpFlowPage = await readFile('site/mcp-flow.html', 'utf8')
  assert.match(mcpFlowPage, /rag_repo\.core/)
  assert.match(mcpFlowPage, /without partial results/)
  assert.match(mcpFlowPage, /href="mcp-flow\.svg">Open the full-size diagram to zoom/)
  assert.match(mcpFlowPage, /href="index\.html"/)
  assert.doesNotMatch(mcpFlowPage, /(?:src|href)="https?:\/\//)
  assert.deepEqual(await readFile('site/mcp-flow.html'), await readFile('mcp-flow.html'))
  for (const asset of [
    'demo.html', 'search-modes-demo.webm', 'mcp-search-demo.webm', 'streamlit/record-search-modes.js',
    'mcp-vscode-demo.webm', 'ollama-vscode.webm',
    'mcp/run-mcp-showcase.py', 'mcp/record-mcp-demo.mjs', 'mcp-showcase.md',
    'mcp/browser/mcp-browser-demo.html', 'mcp/browser/mcp-browser-demo.css', 'mcp/browser/mcp-browser-demo.js',
    'mcp/vscode/vscode-window-share.html', 'mcp/vscode/record-vscode-window-share.js',
    'mcp/vscode/record-vscode-external.mjs', 'vscode-window-share.md',
  ]) {
    assert.deepEqual(await readFile(`site/videos/${asset}`), await readFile(`../../docs/videos/${asset}`))
  }
  assert.deepEqual(await readFile('site/ui-desktop.png'), await readFile('../../docs/screenshots/streamlit/ui-desktop.png'))
  assert.doesNotMatch(await readFile('site/theme.css', 'utf8'), /@import|https?:\/\//)
  assert.match(await readFile('site/REVEAL-LICENSE.txt', 'utf8'), /Permission is hereby granted/)
  assert.match(await readFile('site/SOURCE-SANS-PRO-LICENSE.txt', 'utf8'), /SIL OPEN FONT LICENSE/)
  const notices = await readFile('site/THIRD-PARTY-NOTICES.txt', 'utf8')
  assert.match(notices, /MarkedJS/)
  assert.match(notices, /Copyright \(c\) 2021 @markedjs/)
  assert.match(notices, /Copyright \(c\) 2016, othree/)
  assert.match(notices, /Copyright \(c\) 2017-2021 Rik Schennink/)

  const plugin = {}
  let options
  runInNewContext(await readFile('site/presentation.js', 'utf8'), {
    RevealMarkdown: plugin,
    Reveal: { initialize: (value) => { options = value; return new Promise(() => {}) } },
  })
  assert.equal(options.hash, true)
  assert.equal(options.plugins[0], plugin)
})

test('video demo page publishes its video and recording scripts at working relative paths', async () => {
  const demo = await readFile('../../docs/videos/demo.html', 'utf8')
  assert.match(demo, /<video controls/)
  assert.match(demo, /preload="none"/)
  assert.match(demo, /aria-describedby="search-description"/)
  assert.match(demo, /<source src="search-modes-demo\.webm"/)
  assert.match(demo, /href="search-modes-demo\.webm" download/)
  assert.match(demo, /<source src="mcp-search-demo\.webm"/)
  assert.match(demo, /href="mcp-search-demo\.webm" download/)
  assert.match(demo, /aria-describedby="mcp-description"/)
  assert.match(demo, /<source src="mcp-vscode-demo\.webm"/)
  assert.match(demo, /href="mcp-vscode-demo\.webm" download/)
  assert.match(demo, /aria-describedby="vscode-description vscode-limitations"/)
  assert.match(demo, /<source src="ollama-vscode\.webm"/)
  assert.match(demo, /href="ollama-vscode\.webm" download/)
  assert.match(demo, /aria-describedby="ollama-description ollama-limitations"/)
  for (const id of ['search-transcript', 'mcp-transcript', 'vscode-transcript', 'ollama-transcript']) {
    assert.match(demo, new RegExp(`<details id="${id}">\\s*<summary>[^<]*transcript</summary>`))
  }
  assert.match(demo, /show me helloworld in html in this chat/)
  assert.match(demo, /docs\/ux\/README\.md:29/)
  assert.doesNotMatch(demo, /lockfile citations are inaccurate|need source verification/)
  assert.doesNotMatch(demo, /VS Code workflow summary|MCP showcase runner|VS Code window-share recording setup|Two MCP recording paths/)
  assert.doesNotMatch(demo, /no VS Code recording is included|VS Code prompt entry and tool expansion remain manual/)
  assert.doesNotMatch(demo, /No MCP video is included|No new MCP video is published here/)
  assert.match(demo, /href="streamlit\/record-search-modes\.js"/)
  assert.match(demo, /href="mcp\/run-mcp-showcase\.py"/)
  assert.match(demo, /href="mcp\/vscode\/vscode-window-share\.html"/)
  assert.match(demo, /href="mcp\/vscode\/record-vscode-window-share\.js"/)
  assert.match(demo, /local Streamlit application, a dedicated MCP browser client and VS Code/)
  assert.match(demo, /local Ollama chat in VS Code/)
  assert.match(demo, /approximate timestamps/)
  assert.doesNotMatch(demo, /\bexisting\b/i)
  assert.doesNotMatch(demo, /(?:src|href)="https?:\/\//)

  const readme = await readFile('../../README.md', 'utf8')
  assert.match(readme, /\[Open demo page\]\(https:\/\/wmorgan69\.github\.io\/local-ai-rag-assistant\/videos\/demo\.html\)/)
  assert.doesNotMatch(readme, /\[Watch demo video\]\([^)]*\.webm\)/)

  const assets = [
    'search-modes-demo.webm',
    'mcp-search-demo.webm',
    'mcp-vscode-demo.webm',
    'ollama-vscode.webm',
    'streamlit/record-search-modes.js',
    'mcp/run-mcp-showcase.py',
    'mcp/record-mcp-demo.mjs',
    'mcp/browser/mcp-browser-demo.html',
    'mcp/browser/mcp-browser-demo.css',
    'mcp/browser/mcp-browser-demo.js',
    'mcp-showcase.md',
    'mcp/vscode/vscode-window-share.html',
    'mcp/vscode/record-vscode-window-share.js',
    'mcp/vscode/record-vscode-external.mjs',
    'vscode-window-share.md',
  ]
  for (const asset of assets) {
    assert.ok((await readFile(`../../docs/videos/${asset}`)).length > 0, `${asset} exists`)
  }
  const sharePage = await readFile('../../docs/videos/mcp/vscode/vscode-window-share.html', 'utf8')
  assert.match(sharePage, /startButton\.addEventListener\('click'/)
  assert.match(sharePage, /getDisplayMedia/)
  assert.match(sharePage, /manually select the VS Code window/)
  assert.match(sharePage, /does not record by itself/)
  assert.match(sharePage, /if \(surface === 'window'\)/)
  assert.match(sharePage, /reviewed\.checked = false;[\s\S]*reviewed\.disabled = true;/)
  assert.match(sharePage, /body\.recording main > :not\(#window-preview\):not\(#share-controls\)/)
  assert.match(sharePage, /id="share-controls"[\s\S]*?id="stop-sharing"/)
  assert.doesNotMatch(sharePage, /(?:src|href)="https?:\/\//)

  const shareGuide = await readFile('../../docs/videos/vscode-window-share.md', 'utf8')
  assert.match(shareGuide, /Integrated Browser returned `NotSupportedError`/)
  assert.match(shareGuide, /VS Code MCP search\s+returned the\s+correct synthetic excerpt/)
  assert.match(shareGuide, /generated link\s+did not open\s+from the parent workspace/)
  assert.match(shareGuide, /Obtain the user's participation/)
  assert.match(shareGuide, /serializes pending picker requests/)
  assert.match(shareGuide, /cancels startup\s+immediately/)
  assert.match(shareGuide, /node_modules\\playwright\\cli\.js install chromium/)
  assert.match(shareGuide, /PLAYWRIGHT_SKIP_BROWSER_GC=1/)
  assert.match(shareGuide, /record-vscode-external\.mjs/)

  const recorder = await readFile('../../docs/videos/streamlit/record-search-modes.js', 'utf8')
  assert.match(recorder, /session-storage/)
  assert.doesNotMatch(recorder, /C:\\\\Users\\\\wmorg/)

  const workflow = await readFile('../../.github/workflows/pages.yml', 'utf8')
  assert.match(workflow, /npm run slides/)
  assert.match(workflow, /path: apps\/presentation\/site/)
  for (const asset of ['demo.html', ...assets]) {
    assert.match(
      workflow,
      new RegExp(`test -s apps/presentation/site/videos/${asset.replaceAll('.', '\\.')}`),
    )
  }
})

test('slide content fits desktop and mobile viewports and images remain zoomable', async () => {
  const browser = await chromium.launch({ headless: true })
  try {
    for (const [width, height] of [[1366, 768], [934, 768], [320, 700], [390, 844], [1920, 1080]]) {
      const page = await browser.newPage({ viewport: { width, height } })
      await page.goto(new URL('../site/index.html', import.meta.url).href)
      await page.waitForFunction(() => window.Reveal?.isReady() && document.querySelectorAll('.slide-image').length > 0)
      await page.evaluate(() => window.Reveal.configure({ transition: 'none' }))
      const count = await page.locator('.reveal .slides > section').count()
      for (let index = 0; index < count; index += 1) {
        await page.evaluate(async (slide) => {
          window.Reveal.slide(slide)
          await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
        }, index)
        const overflow = await page.evaluate(() => {
          const slide = document.querySelector('.reveal .slides > section.present')
          return [...slide.querySelectorAll('h1,h2,h3,p,li,pre,.slide-image')]
            .filter(element => {
              const rect = element.getBoundingClientRect()
              return rect.width > 0 && rect.height > 0
                && (rect.top < -1 || rect.left < -1 || rect.bottom > innerHeight + 1 || rect.right > innerWidth + 1)
            })
            .map(element => element.textContent.trim().slice(0, 80))
        })
        assert.deepEqual(overflow, [], `${width}x${height}, slide ${index}: ${overflow.join(', ')}`)
        if (await page.locator('.reveal .slides > section.present h2').allTextContents().then(headings => headings[0] === 'Optional VS Code Ollama integration')) {
          const option = page.locator('.reveal .slides > section.present p code')
            .filter({ hasText: '--host-ollama' })
          assert.equal(await option.count(), 1, `${width}x${height}: Ollama option is present`)
          assert.equal(await option.evaluate(element => element.getClientRects().length), 1,
            `${width}x${height}: Ollama option stays on one line`)
        }
      }
      for (const [heading, imageName] of [
        ['Docker composition: frontend and ingress', /Zoom image: Declared frontend and ingress topology/],
        ['Docker composition: backend and infrastructure', /Zoom image: Declared backend topology/],
        ['Choose a frontend', /Zoom image: Landing page offering Streamlit/],
        ['Streamlit UI', /Zoom image: Streamlit Chat screenshot/],
        ['Avalonia desktop', /Zoom image: Avalonia desktop showing a ready repository/],
      ]) {
        await page.evaluate((title) => {
          const slides = [...document.querySelectorAll('.reveal .slides > section')]
          window.Reveal.slide(slides.findIndex(slide => slide.querySelector('h2')?.textContent === title))
        }, heading)
        const button = page.getByRole('button', { name: imageName })
        assert.ok(await button.locator('img').evaluate(image => image.complete && image.naturalWidth > 0))
        await button.click()
        const viewer = page.getByRole('dialog', { name: 'Slide image viewer' })
        assert.equal(await viewer.isVisible(), true)
        await viewer.getByRole('button', { name: 'Zoom in' }).click()
        assert.equal(await viewer.locator('output').textContent(), '150%')
        await viewer.getByRole('button', { name: 'Close' }).click()
      }
      await page.close()
    }
  } finally {
    await browser.close()
  }
})

test('composition descriptions are readable on a narrow screen', async () => {
  const browser = await chromium.launch({ headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 320, height: 800 } })
    for (const section of ['frontend', 'backend']) {
      await page.goto(`${new URL('../site/compose-flow.html', import.meta.url).href}#${section}`)
      assert.equal(await page.locator(`#${section}`).isVisible(), true)
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
      assert.equal(await page.getByRole('link', { name: 'Return to the presentation' }).first().getAttribute('href'), 'index.html')
    }
  } finally {
    await browser.close()
  }
})

test('MCP flow summary precedes a responsive diagram with a full-size link', async () => {
  const browser = await chromium.launch({ headless: true })
  try {
    for (const width of [320, 1280]) {
      const page = await browser.newPage({ viewport: { width, height: 800 } })
      await page.goto(new URL('../site/mcp-flow.html', import.meta.url).href)
      const layout = await page.evaluate(() => {
        const summary = document.querySelector('main ol')
        const image = document.querySelector('figure img')
        const rect = image.getBoundingClientRect()
        return {
          summaryBeforeDiagram: Boolean(summary.compareDocumentPosition(image) & Node.DOCUMENT_POSITION_FOLLOWING),
          imageLoaded: image.naturalWidth > 0,
          imageFits: rect.left >= 0 && rect.right <= document.documentElement.clientWidth,
          pageFits: document.documentElement.scrollWidth <= document.documentElement.clientWidth,
        }
      })
      assert.deepEqual(layout, { summaryBeforeDiagram: true, imageLoaded: true, imageFits: true, pageFits: true })
      await page.getByRole('link', { name: 'Open the full-size diagram to zoom' }).click()
      assert.match(page.url(), /mcp-flow\.svg$/)
      await page.close()
    }
  } finally {
    await browser.close()
  }
})

test('transcripts open by keyboard without overflowing a narrow viewport', async () => {
  const browser = await chromium.launch({ headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 320, height: 800 } })
    await page.goto(new URL('../../../docs/videos/demo.html', import.meta.url).href)
    for (const id of ['search-transcript', 'mcp-transcript', 'vscode-transcript', 'ollama-transcript']) {
      const details = page.locator(`#${id}`)
      await details.locator('summary').focus()
      await page.keyboard.press('Enter')
      assert.equal(await details.evaluate(element => element.open), true, `${id} opens`)
    }
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth), true)
  } finally {
    await browser.close()
  }
})

test('window-share recorder gates capture and always stops a started screencast', async () => {
  const require = createRequire(import.meta.url)
  const record = require('../../../docs/videos/mcp/vscode/record-vscode-window-share.js')
  const runRecorder = (page) => record(page, 'C:/session/vscode-window-share.webm', 1000)

  function makePage({
    reviewed = true,
    visible = true,
    active = true,
    displaySurface = 'window',
    failDuringRecording = false,
    disconnectDuringRecording = false,
    brieflyHidden = false,
    hiddenDuringStop = false,
    failCleanup = false,
  } = {}) {
    const calls = []
    let evaluationCount = 0
    const track = {
      id: 'test-track',
      readyState: 'live',
      getSettings: () => ({ displaySurface }),
    }
    const video = {
      srcObject: {
        active,
        getVideoTracks: () => [track],
      },
      readyState: 2,
      videoWidth: 1280,
      videoHeight: 720,
    }
    const listeners = {}
    const document = {
      visibilityState: visible ? 'visible' : 'hidden',
      querySelector: () => video,
      addEventListener: (name, handler) => { listeners[name] = handler },
      removeEventListener: name => { delete listeners[name] },
    }
    return {
      calls,
      evaluate: async (callback, argument) => {
        evaluationCount += 1
        if (evaluationCount === 2) return { width: 1280, height: 720 }
        if (callback.toString().includes('removeEventListener') && failCleanup) {
          throw new Error('test cleanup failure')
        }
        if (evaluationCount === 3 || callback.toString().includes('removeEventListener')) {
          return runInNewContext(`(${callback.toString()})`, { document })()
        }
        if (evaluationCount === 4) {
          calls.push(['wait', argument.duration])
          if (failDuringRecording) throw new Error('test recording failure')
          let intervalCallback
          let timeoutCallback
          const wait = runInNewContext(`(${callback.toString()})`, {
            document,
            setInterval: handler => { intervalCallback = handler; return 1 },
            clearInterval: () => {},
            setTimeout: handler => { timeoutCallback = handler; return 2 },
            clearTimeout: () => {},
          })(argument)
          if (disconnectDuringRecording) {
            track.readyState = 'ended'
            intervalCallback()
          } else if (brieflyHidden) {
            document.visibilityState = 'hidden'
            listeners.visibilitychange()
            document.visibilityState = 'visible'
            intervalCallback()
          } else {
            timeoutCallback()
          }
          return wait
        }
        return visible ? 'visible' : 'hidden'
      },
      locator: (selector) => {
        if (selector === '#content-reviewed') return { isChecked: async () => reviewed }
        if (selector === '#window-preview') return { evaluate: async (callback, arg) => callback(video, arg) }
        throw new Error(`Unexpected selector: ${selector}`)
      },
      screencast: {
        start: async (options) => calls.push(['start', options]),
        showActions: async () => calls.push(['showActions']),
        showChapter: async (title) => calls.push(['showChapter', title]),
        stop: async () => {
          calls.push(['stop'])
          if (hiddenDuringStop) {
            document.visibilityState = 'hidden'
            listeners.visibilitychange()
            document.visibilityState = 'visible'
          }
        },
      },
    }
  }

  const unchecked = makePage({ reviewed: false })
  await assert.rejects(runRecorder(unchecked), /confirm the approved, non-sensitive content/)
  assert.equal(unchecked.calls.some(([name]) => name === 'start'), false)

  const inactive = makePage({ active: false })
  await assert.rejects(runRecorder(inactive), /live window-surface preview/)
  assert.equal(inactive.calls.some(([name]) => name === 'start'), false)

  const wrongSurface = makePage({ displaySurface: 'monitor' })
  await assert.rejects(runRecorder(wrongSurface), /live window-surface preview/)
  assert.equal(wrongSurface.calls.some(([name]) => name === 'start'), false)

  const hidden = makePage({ visible: false })
  await assert.rejects(runRecorder(hidden), /must be visible/)
  assert.equal(hidden.calls.some(([name]) => name === 'start'), false)

  const successful = makePage()
  const result = await runRecorder(successful)
  assert.equal(result.videoPath, 'C:/session/vscode-window-share.webm')
  assert.equal(result.recordingDurationMs, 1000)
  assert.equal(successful.calls[0][0], 'start')
  assert.equal(successful.calls.at(-1)[0], 'stop')

  const longerTake = makePage()
  await record(longerTake, 'C:/session/vscode-window-share.webm', 90000)
  assert.deepEqual(longerTake.calls.find(([name]) => name === 'wait'), ['wait', 90000])
  assert.equal(longerTake.calls.at(-1)[0], 'stop')

  const failedAfterStart = makePage({ failDuringRecording: true })
  await assert.rejects(runRecorder(failedAfterStart), /test recording failure/)
  assert.equal(failedAfterStart.calls.some(([name]) => name === 'start'), true)
  assert.equal(failedAfterStart.calls.at(-1)[0], 'stop')

  const disconnected = makePage({ disconnectDuringRecording: true })
  await assert.rejects(runRecorder(disconnected), /preview stopped or became hidden/)
  assert.equal(disconnected.calls.at(-1)[0], 'stop')

  const brieflyHidden = makePage({ brieflyHidden: true })
  await assert.rejects(runRecorder(brieflyHidden), /preview stopped or became hidden/)
  assert.equal(brieflyHidden.calls.at(-1)[0], 'stop')

  const hiddenDuringStop = makePage({ hiddenDuringStop: true })
  await assert.rejects(runRecorder(hiddenDuringStop), /preview stopped or became hidden/)

  const cleanupFailed = makePage({ failDuringRecording: true, failCleanup: true })
  await assert.rejects(runRecorder(cleanupFailed), error => {
    assert.ok(error instanceof AggregateError)
    assert.match(error.errors[0].message, /test recording failure/)
    assert.match(error.errors[1].message, /test cleanup failure/)
    return true
  })
})

test('window-share page serializes pending picker requests and denies unsafe surface confirmation', async () => {
  const html = await readFile('../../docs/videos/mcp/vscode/vscode-window-share.html', 'utf8')
  const scriptPattern = /<script>([\s\S]*?)<\/script>/i
  const script = html.match(scriptPattern)?.[1]
  assert.ok(script, 'the page includes its user-activated sharing script')
  const uppercaseHtml = html.replaceAll('<script>', '<SCRIPT>').replaceAll('</script>', '</SCRIPT>')
  assert.equal(uppercaseHtml.match(scriptPattern)?.[1], script)

  class Element {
    listeners = {}
    disabled = false
    checked = false
    textContent = ''
    srcObject = null
    addEventListener(name, callback) { this.listeners[name] = callback }
    play() { return Promise.resolve() }
  }
  const preview = new Element()
  const startButton = new Element()
  const stopButton = new Element()
  const reviewed = new Element()
  const status = new Element()
  const elements = {
    '#window-preview': preview,
    '#start-sharing': startButton,
    '#stop-sharing': stopButton,
    '#content-reviewed': reviewed,
    '#share-status': status,
  }
  let resolvePermission
  let requestCount = 0
  let endActiveTrack
  const permission = new Promise((resolve) => { resolvePermission = resolve })
  const track = {
    readyState: 'live',
    stop() {},
    getSettings: () => ({ displaySurface: 'monitor' }),
    addEventListener: (name, callback) => {
      if (name === 'ended') endActiveTrack = callback
    },
  }
  const stream = { getTracks: () => [track], getVideoTracks: () => [track] }
  runInNewContext(script, {
    document: { querySelector: (selector) => elements[selector] },
    navigator: {
      mediaDevices: {
        getDisplayMedia: () => {
          requestCount += 1
          return permission
        },
      },
    },
  })

  const start = startButton.listeners.click
  const firstRequest = start()
  assert.equal(startButton.disabled, true)
  assert.equal(stopButton.disabled, true)
  assert.match(status.textContent, /Waiting for you to choose a window/)
  await start()
  assert.equal(requestCount, 1)

  resolvePermission(stream)
  await firstRequest
  assert.equal(preview.srcObject, stream)
  assert.equal(startButton.disabled, true)
  assert.equal(stopButton.disabled, false)
  assert.equal(reviewed.disabled, true)
  assert.equal(status.textContent.includes('surface type: monitor'), true)
  track.readyState = 'ended'
  endActiveTrack()
  assert.equal(preview.srcObject, null)
  assert.equal(startButton.disabled, false)
  assert.equal(stopButton.disabled, true)
  assert.match(status.textContent, /Window sharing ended/)

  const retryElements = {
    '#window-preview': new Element(),
    '#start-sharing': new Element(),
    '#stop-sharing': new Element(),
    '#content-reviewed': new Element(),
    '#share-status': new Element(),
  }
  const denied = Object.assign(new Error('permission denied'), { name: 'NotAllowedError' })
  let retryCount = 0
  let resolveRetry
  const retryPermission = new Promise((resolve) => { resolveRetry = resolve })
  const windowTrack = {
    readyState: 'live',
    stop() {},
    getSettings: () => ({ displaySurface: 'window' }),
    addEventListener() {},
  }
  const windowStream = { getTracks: () => [windowTrack], getVideoTracks: () => [windowTrack] }
  runInNewContext(script, {
    document: { querySelector: (selector) => retryElements[selector] },
    navigator: {
      mediaDevices: {
        getDisplayMedia: () => {
          retryCount += 1
          return retryCount === 1 ? Promise.reject(denied) : retryPermission
        },
      },
    },
  })
  const retryStart = retryElements['#start-sharing']
  await retryStart.listeners.click()
  assert.equal(retryStart.disabled, false)
  assert.equal(retryElements['#stop-sharing'].disabled, true)
  assert.equal(retryElements['#content-reviewed'].disabled, true)
  assert.equal(retryElements['#window-preview'].srcObject, null)
  assert.match(retryElements['#share-status'].textContent, /NotAllowedError/)

  const retry = retryStart.listeners.click()
  assert.equal(retryStart.disabled, true)
  assert.equal(retryCount, 2)
  resolveRetry(windowStream)
  await retry
  assert.equal(retryElements['#window-preview'].srcObject, windowStream)
  assert.equal(retryElements['#content-reviewed'].disabled, false)
  assert.equal(retryElements['#stop-sharing'].disabled, false)

  const endedElements = {
    '#window-preview': new Element(),
    '#start-sharing': new Element(),
    '#stop-sharing': new Element(),
    '#content-reviewed': new Element(),
    '#share-status': new Element(),
  }
  let endTrack
  let resolvePlay
  let signalPlayStarted
  const previewStarted = new Promise((resolve) => { signalPlayStarted = resolve })
  const previewPlayback = new Promise((resolve) => { resolvePlay = resolve })
  endedElements['#window-preview'].play = () => {
    signalPlayStarted()
    return previewPlayback
  }
  const endedTrack = {
    readyState: 'live',
    stop() { this.readyState = 'ended' },
    getSettings: () => ({ displaySurface: 'window' }),
    addEventListener: (name, callback) => {
      if (name === 'ended') endTrack = callback
    },
  }
  const endedStream = { getTracks: () => [endedTrack], getVideoTracks: () => [endedTrack] }
  runInNewContext(script, {
    document: { querySelector: (selector) => endedElements[selector] },
    navigator: { mediaDevices: { getDisplayMedia: () => Promise.resolve(endedStream) } },
  })
  const startingEndedShare = endedElements['#start-sharing'].listeners.click()
  await previewStarted
  endedTrack.readyState = 'ended'
  endTrack()
  assert.equal(endedElements['#window-preview'].srcObject, null)
  assert.equal(endedElements['#start-sharing'].disabled, false)
  assert.equal(endedElements['#stop-sharing'].disabled, true)
  assert.equal(endedElements['#content-reviewed'].disabled, true)
  resolvePlay()
  await startingEndedShare
  assert.equal(endedElements['#window-preview'].srcObject, null)
  assert.equal(endedElements['#start-sharing'].disabled, false)
  assert.equal(endedElements['#stop-sharing'].disabled, true)
  assert.equal(endedElements['#content-reviewed'].disabled, true)
  assert.match(endedElements['#share-status'].textContent, /Window sharing ended/)
})

test('build refuses to publish unexpected files without deleting them', async () => {
  for (const unexpected of ['site/unexpected-test-file', 'site/videos/mcp/browser/unexpected-test-file']) {
    await writeFile(unexpected, 'preserve', { flag: 'wx' })
    try {
      const result = spawnSync(process.execPath, ['dist/build-slides.js'], { encoding: 'utf8' })
      assert.notEqual(result.status, 0)
      assert.match(result.stderr, /Unexpected item/)
      assert.equal(await readFile(unexpected, 'utf8'), 'preserve')
    } finally {
      await unlink(unexpected)
    }
  }
})

test('slide images open a viewer with bounded zoom and reset on reopening', async () => {
  class Element {
    listeners = {}
    children = []
    style = {}
    addEventListener(name, callback) { this.listeners[name] = callback }
    append(child) { this.children.push(child) }
    setAttribute(name, value) { this[name] = value }
    click() { this.listeners.click() }
  }
  const image = Object.assign(new Element(), { naturalWidth: 1400, naturalHeight: 700, complete: true })
  const slideImage = Object.assign(new Element(), {
    alt: 'Diagram', src: 'diagram.svg',
    replaceWith(button) { this.button = button },
  })
  const viewport = Object.assign(new Element(), { clientWidth: 800, clientHeight: 500 })
  const zoomIn = new Element()
  const zoomOut = new Element()
  const close = new Element()
  const output = new Element()
  const error = new Element()
  const viewer = Object.assign(new Element(), {
    open: false,
    showModal() { this.open = true },
    close() { this.open = false },
    querySelector(selector) {
      return {
        '.image-viewer__viewport': viewport, img: image, '[data-zoom-in]': zoomIn,
        '[data-zoom-out]': zoomOut, '[data-close]': close, output, '.image-viewer__error': error,
      }[selector]
    },
  })
  const document = Object.assign(new Element(), {
    querySelector: () => viewer,
    querySelectorAll: () => [slideImage],
    createElement: () => new Element(),
  })
  runInNewContext(await readFile('site/presentation.js', 'utf8'), {
    RevealMarkdown: {},
    Reveal: { initialize: () => Promise.resolve() },
    document,
    window: new Element(),
  })
  await new Promise((resolve) => setImmediate(resolve))

  slideImage.button.click()
  assert.equal(viewer.open, true)
  assert.equal(image.alt, 'Diagram')
  assert.equal(image.style.width, '800px')
  assert.equal(zoomOut.disabled, true)
  for (let i = 0; i < 10; i++) zoomIn.click()
  assert.equal(image.style.width, '3200px')
  assert.equal(output.textContent, '400%')
  assert.equal(zoomIn.disabled, true)
  close.click()
  assert.equal(viewer.open, false)
  slideImage.button.click()
  assert.equal(output.textContent, '100%')
  assert.equal(image.style.width, '800px')
  image.listeners.error()
  assert.equal(error.hidden, false)
  assert.equal(zoomIn.disabled, true)
  image.listeners.load()
  assert.equal(error.hidden, true)
  assert.equal(zoomIn.disabled, false)
})
