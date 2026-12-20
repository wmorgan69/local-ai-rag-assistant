import { createRequire } from 'node:module'
import { readFile } from 'node:fs/promises'
import { installRecordingControl, recordAndPublish, startPreviewServer, validateVideoPath } from '../mcp/vscode/record-vscode-external.mjs'

const require = createRequire(new URL('../../../apps/presentation/package.json', import.meta.url))
const { chromium } = require('playwright')
const scenarios = {
  install: {
    title: 'Ollama: official VS Code extension installation',
    seconds: 55,
    steps: 'Show the official Ollama.ollama marketplace entry, install it once, and show its installed state. Do not select another extension.',
  },
  chat: {
    title: 'VS Code: local mimo-v2.6:9b chat',
    seconds: 90,
    steps: 'Show mimo-v2.6:9b selected from the local Ollama provider. Enter exactly "show me helloworld in html in this chat" in a new chat and show the actual response. Do not use Auto or a cloud model.',
  },
  tool: {
    title: 'VS Code: local Ollama read-only tool test',
    seconds: 90,
    steps: 'Use only the approved synthetic demo.txt file. Show mimo-v2.6:9b selected, enter the approved read-only prompt, and expand the actual read-only tool result and final answer. Stop on any request to run a shell, edit files, or use another model.',
  },
  combined: {
    title: 'VS Code: Ollama install, local chat and read-only tool',
    seconds: 180,
    steps: 'Open the synthetic ollama-demo-workspace from the Welcome page. Show the official Ollama.ollama extension installation if it is not already installed. In a new local chat, select mimo-v2.6:9b and send exactly "show me helloworld in html in this chat". Then send the approved read-only prompt for demo.txt and expand the actual file-read tool result. Do not use Auto/cloud models, run shell commands, or edit files.',
  },
}
if (process.argv.length !== 4 || !Object.hasOwn(scenarios, process.argv[2])) {
  throw new Error('Usage: node record-ollama-vscode.mjs <install|chat|tool|combined> <absolute-new-video.webm>')
}
const scenario = scenarios[process.argv[2]]
const output = await validateVideoPath(process.argv[3])
const original = await readFile(new URL('../mcp/vscode/vscode-window-share.html', import.meta.url), 'utf8')
const html = original
  .replace('<h1>VS Code window-share preview</h1>', `<h1>${scenario.title}</h1>`)
  .replace(/<ol>[\s\S]*?<\/ol>/, `<ol>
    <li>Use a dedicated VS Code window containing only the approved synthetic demo workspace. Close unrelated tabs and notifications.</li>
    <li>${scenario.steps}</li>
    <li>Choose Start window sharing and manually select only that VS Code window in the permission picker. Do not select a whole screen or another application.</li>
    <li>Inspect the live preview, check the content-review box, and wait until the operator is ready before pressing Start recording.</li>
    <li>No audio is captured. This is a private review draft, not permission to publish.</li>
  </ol>`)
  .replace("the approved public repository's MCP search", 'the approved local Ollama installation or synthetic test')
const server = await startPreviewServer()
let browser
try {
  browser = await chromium.launch({ headless: false })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  await page.route('**/vscode-window-share.html', route => route.fulfill({
    status: 200,
    contentType: 'text/html; charset=utf-8',
    body: html,
  }))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error('Missing local preview address.')
  await page.goto(`http://127.0.0.1:${address.port}/vscode-window-share.html`)
  await installRecordingControl(page, scenario.seconds)
  console.log(`Private draft: ${output}`)
  console.log('Manually choose the approved VS Code window and review the preview. Do not start until the operator is ready.')
  await page.waitForFunction(
    () => document.querySelector('#start-recording')?.dataset.started === 'true',
    null,
    { timeout: 0 },
  )
  console.log(`RECORDING: ${scenario.title}`)
  await recordAndPublish(page, output, scenario.seconds * 1000, scenario.title)
  console.log(`SAVED: ${output}`)
  console.log('Review the entire take before sharing. No media has been copied into the repository.')
} finally {
  try {
    if (browser) await browser.close()
  } finally {
    await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
  }
}
