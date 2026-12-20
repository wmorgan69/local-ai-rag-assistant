import { execFile } from 'node:child_process'
import { createRequire } from 'node:module'
import { lstat, mkdtemp, open, readFile, rmdir, unlink } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { publishVideo, recordVscodeDemo, requireExternalDirectory, validateVideoPath } from './vscode/record-vscode-external.mjs'

const root = fileURLToPath(new URL('../../..', import.meta.url))
const require = createRequire(path.join(root, 'apps', 'presentation', 'package.json'))
const { chromium } = require('playwright')
const origin = 'http://127.0.0.1/mcp-demo/'
const recordingViewport = { width: 1024, height: 640 }
export const query = 'What UI frameworks are used?'

export function runPython(args, active = new Set()) {
  let child
  let inputError
  const promise = new Promise((resolve, reject) => {
    child = execFile('python', [
      path.join(root, 'docs', 'videos', 'mcp', 'run-mcp-showcase.py'), ...args,
    ], { cwd: root, timeout: 90000, maxBuffer: 2 * 1024 * 1024, windowsHide: true }, (error, stdout) => {
      if (error && inputError) reject(new AggregateError([error, inputError], 'MCP worker and cancellation input failed'))
      else if (error || inputError) reject(error || inputError)
      else resolve(stdout)
    })
    child.stdin.on('error', error => { inputError = error })
    child.stderr.pipe(process.stderr)
  })
  const worker = { promise, cancel: () => { if (child.stdin.writable) child.stdin.end('cancel\n') } }
  active.add(worker)
  promise.then(() => active.delete(worker), () => active.delete(worker))
  return promise
}

export async function pinImage(args, run = runPython) {
  const image = (await run([...args, '--browser-image'])).trim()
  if (!/^sha256:[0-9a-f]{64}$/.test(image)) throw new Error('Expected an immutable local MCP image ID.')
  const pinned = []
  for (let index = 0; index < args.length; index += 2) {
    if (args[index] !== '--image') pinned.push(args[index], args[index + 1])
  }
  return { image, args: [...pinned, '--image', image] }
}

export async function callLiveTool(tool, args, active) {
  if (!['list_repositories', 'search_repositories'].includes(tool)) {
    throw new Error('Only the two read-only MCP demo tools are allowed.')
  }
  const stdout = await runPython([...args, '--browser-tool', tool], active)
  return JSON.parse(stdout)
}

export async function createDemoPage(browser, callTool, viewport = recordingViewport) {
  const page = await browser.newPage({ viewport, serviceWorkers: 'block' })
  const assets = new Map()
  for (const [file, type] of [
    ['mcp-browser-demo.html', 'text/html'],
    ['mcp-browser-demo.css', 'text/css'],
    ['mcp-browser-demo.js', 'text/javascript'],
  ]) {
    assets.set(file, { body: await readFile(new URL(`./browser/${file}`, import.meta.url)), contentType: type })
  }
  let repositoryId
  await page.exposeBinding('callMcpTool', async ({ frame }, tool, input) => {
    if (frame !== page.mainFrame() || frame.url() !== origin) {
      throw new Error('MCP calls are restricted to the local demo main frame.')
    }
    if (tool === 'list_repositories' && JSON.stringify(input) === '{}') {
      const output = await callTool(tool, input)
      const records = output?.repositories
      if (!Array.isArray(records) || records.length !== 1
        || typeof records[0].repository_id !== 'string'
        || records[0].index_status !== 'current' || records[0].availability !== 'available') {
        throw new Error('Expected one available repository with a current index.')
      }
      repositoryId = records[0].repository_id
      return output
    }
    if (tool !== 'search_repositories' || !repositoryId
      || input?.query !== query || input?.method !== 'semantic'
      || input?.repository_id !== repositoryId
      || Object.keys(input).sort().join(',') !== 'method,query,repository_id') {
      throw new Error('Only the approved exact question, semantic method and discovered scope are allowed.')
    }
    const output = await callTool(tool, input)
    if (output?.method !== 'semantic') {
      throw new Error('Search did not return the requested semantic method.')
    }
    if (!Array.isArray(output?.sources) || output.sources.length === 0) {
      throw new Error('Search returned no source evidence.')
    }
    for (const source of output.sources) {
      if (typeof source?.path !== 'string' || !source.path
        || typeof source.excerpt !== 'string' || !source.excerpt
        || !Number.isInteger(source.start_line) || !Number.isInteger(source.end_line)
        || source.start_line < 1 || source.end_line < source.start_line) {
        throw new Error('Search returned evidence without a valid citation.')
      }
    }
    return output
  })
  await page.route('**/*', async route => {
    const url = route.request().url()
    const file = url === origin ? 'mcp-browser-demo.html' : url.slice(origin.length)
    const asset = url.startsWith(origin) ? assets.get(file) : undefined
    if (!asset || route.request().method() !== 'GET') {
      await route.abort('blockedbyclient')
      return
    }
    await route.fulfill({
      ...asset,
      headers: {
        'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'",
        'X-Content-Type-Options': 'nosniff',
      },
    })
  })
  await page.goto(origin)
  return page
}

async function waitForStatus(page, selector, text, timeout = 60000) {
  await page.waitForFunction(
    ({ selector, text }) => !document.querySelector('#error').hidden
      || document.querySelector(selector).textContent.includes(text),
    { selector, text }, { timeout },
  )
  if (await page.locator('#error').isVisible()) {
    throw new Error(await page.locator('#error').innerText())
  }
}

export async function playScenario(page, recording = false) {
  if (await page.locator('#question').inputValue() !== '') {
    throw new Error('Recording must begin with an empty question input.')
  }
  const scrollTo = async selector => {
    if (!recording) {
      await page.locator(selector).scrollIntoViewIfNeeded()
      return
    }
    await page.locator(selector).evaluate(element => new Promise(resolve => {
      const start = window.scrollY
      const target = Math.max(0, Math.min(
        document.documentElement.scrollHeight - window.innerHeight,
        start + element.getBoundingClientRect().top - 24,
      ))
      const began = performance.now()
      const step = now => {
        const progress = Math.min((now - began) / 1800, 1)
        const eased = progress * progress * (3 - 2 * progress)
        window.scrollTo(0, start + (target - start) * eased)
        if (progress < 1) requestAnimationFrame(step)
        else resolve()
      }
      requestAnimationFrame(step)
    }))
  }
  await page.waitForTimeout(recording ? 3500 : 0)
  await page.getByRole('button', { name: 'Discover repositories' }).click()
  await waitForStatus(page, '#search-status', 'Ready.')
  await scrollTo('#repositories')
  await page.waitForTimeout(recording ? 2500 : 0)
  await scrollTo('#search-heading')
  await page.waitForTimeout(recording ? 3500 : 0)
  const question = page.getByLabel('Question', { exact: true })
  await question.click()
  await question.pressSequentially(query, { delay: recording ? 85 : 0 })
  if (await page.locator('#question').inputValue() !== query) {
    throw new Error('The visible question does not match the approved search.')
  }
  await page.getByRole('button', { name: 'Search with MCP' }).click()
  await page.locator('#search-call summary').click()
  await scrollTo('#search-call')
  await waitForStatus(page, '#search-status', 'Search complete.', recording ? 25000 : 60000)
  await scrollTo('#results-heading')
  await page.waitForTimeout(recording ? 3500 : 0)
  const source = page.locator('#sources details').filter({ hasText: /\bReact\b/i }).first()
  if (await source.count() !== 1) throw new Error('No React source evidence was returned; do not record a success demo.')
  await source.locator('summary').click()
  await scrollTo('#sources details[open]')
  await page.waitForTimeout(recording ? 6500 : 0)
  await scrollTo('#next-step')
  await page.waitForTimeout(recording ? 10000 : 0)
}

async function requireNewFile(file) {
  try {
    await lstat(file)
  } catch (error) {
    if (error.code === 'ENOENT') return
    throw error
  }
  throw new Error(`Refusing to overwrite existing output: ${file}`)
}

export async function assertCaptureViewport(page, install = false) {
  const valid = await page.evaluate(({ expected, install }) => {
    const invalid = () => document.visibilityState !== 'visible'
      || innerWidth !== expected.width || innerHeight !== expected.height
    if (install) {
      window.__mcpCaptureInterrupted = invalid()
      const rememberInterruption = () => {
        if (invalid()) window.__mcpCaptureInterrupted = true
      }
      addEventListener('resize', rememberInterruption)
      document.addEventListener('visibilitychange', rememberInterruption)
    }
    return !window.__mcpCaptureInterrupted && !invalid()
  }, { expected: recordingViewport, install })
  if (!valid) throw new Error('Browser capture became hidden or changed viewport; inspect the partial video.')
}

export async function recordWithDeadline(page, scenario, duration = 59000, verifyViewport = false) {
  let timer
  let monitor
  const errors = []
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error('Capture reached its under-one-minute deadline.')), duration)
  })
  const interrupted = new Promise((_, reject) => {
    if (!verifyViewport) return
    let checking = false
    monitor = setInterval(async () => {
      if (checking) return
      checking = true
      try {
        await assertCaptureViewport(page)
      } catch (error) {
        reject(error)
      } finally {
        checking = false
      }
    }, 250)
  })
  const runningScenario = Promise.resolve().then(async () => {
    if (verifyViewport) await assertCaptureViewport(page, true)
    await scenario()
    if (verifyViewport) await assertCaptureViewport(page)
  })
  try {
    await Promise.race([runningScenario, deadline, interrupted])
  } catch (error) {
    errors.push(error)
  } finally {
    clearTimeout(timer)
    clearInterval(monitor)
    try {
      await page.screencast.stop()
    } catch (error) {
      errors.push(error)
    }
    if (errors.length) {
      try {
        await page.close()
      } catch (error) {
        errors.push(error)
      }
    }
    await runningScenario.catch(error => {
      if (!errors.includes(error)) errors.push(error)
    })
  }
  if (errors.length) throw new AggregateError(errors, 'Recording failed; inspect partial evidence.')
}

export async function finalizeBrowser(evidence, browser, data, errors) {
  for (const cleanup of [
    async () => { if (browser) await browser.close() },
    () => evidence.writeFile(JSON.stringify({ ...data, complete: errors.length === 0 }, null, 2)),
    () => evidence.close(),
  ]) {
    try {
      await cleanup()
    } catch (error) {
      errors.push(error)
    }
  }
}

export async function recordBrowserDemo(output, args) {
  const videoPath = await validateVideoPath(output)
  const evidencePath = videoPath.replace(/\.webm$/i, '.json')
  await requireNewFile(videoPath)
  const evidence = await open(evidencePath, 'wx')
  const calls = []
  const active = new Set()
  const errors = []
  let image
  let browser
  let directory
  let complete = false
  let acceptingCalls = true
  try {
    const pinned = await pinImage(args, args => runPython(args, active))
    image = pinned.image
    const temporaryRoot = await requireExternalDirectory(os.tmpdir())
    directory = await mkdtemp(path.join(temporaryRoot, 'repo-rag-mcp-browser-'))
    const capture = path.join(directory, 'capture.webm')
    browser = await chromium.launch({
      headless: false,
      args: ['--window-size=1100,800', '--window-position=0,0', '--force-device-scale-factor=1'],
    })
    const page = await createDemoPage(browser, async (tool, input) => {
      if (!acceptingCalls) throw new Error('The recording has stopped; no further MCP workers may start.')
      const output = await callLiveTool(tool, pinned.args, active)
      calls.push({ tool, input, output })
      return output
    })
    await playScenario(page)
    await page.reload()
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.waitForTimeout(500)
    if (await page.evaluate(() => document.visibilityState) !== 'visible') {
      throw new Error('The browser demo must be visible before recording.')
    }
    await page.screencast.start({ path: capture, size: recordingViewport })
    await recordWithDeadline(page, async () => {
      await page.screencast.showActions({
        style: { title: 'display: none', point: 'width: 14px; height: 14px; border-radius: 50%; background: #fbbf24' },
      })
      await playScenario(page, true)
    }, 59000, true)
    await publishVideo(capture, videoPath)
    await unlink(capture)
    await rmdir(directory)
    complete = true
  } catch (error) {
    errors.push(error)
  } finally {
    acceptingCalls = false
    const pending = [...active]
    for (const worker of pending) worker.cancel()
    const results = await Promise.allSettled(pending.map(worker => worker.promise))
    for (const result of results) {
      if (result.status === 'rejected') errors.push(result.reason)
    }
    await finalizeBrowser(evidence, browser, {
      query, image, interface: 'Dedicated browser MCP demo; not VS Code or Streamlit',
      generatedAnswer: false, viewport: recordingViewport, calls,
    }, errors)
    if (!complete && directory) console.error(`Recording failed; inspect any partial evidence in ${directory}.`)
  }
  if (errors.length) throw new AggregateError(errors, 'Browser recording failed.')
  console.log(`Recorded ${videoPath}. Review the complete video before sharing. No LLM answer was generated.`)
}

export function parseArguments(argv) {
  const [client, output, ...args] = argv
  const allowed = new Set(['--runtime', '--container', '--project', '--image', '--repository-url'])
  if (!['browser', 'vscode', 'both'].includes(client) || !output
    || args.length % 2 !== 0 || (client !== 'vscode' && !args.includes('--repository-url'))
    || args.some((arg, index) => index % 2 === 0 && !allowed.has(arg))
    || args.some((arg, index) => index % 2 === 1 && (!arg || arg.startsWith('--')))) {
    throw new Error('Usage: node record-mcp-demo.mjs <browser|vscode|both> <absolute-new-video.webm> --repository-url <approved-public-url> [--runtime podman|docker] [--container name] [--project name] [--image name]')
  }
  return { client, output, args }
}

export async function runDemos({ client, output, args }, drivers = { browser: recordBrowserDemo, vscode: recordVscodeDemo }) {
  const base = await validateVideoPath(output)
  const browserPath = client === 'both' ? base.replace(/\.webm$/i, '-browser.webm') : base
  const vscodePath = client === 'both' ? base.replace(/\.webm$/i, '-vscode.webm') : base
  const paths = client === 'both' ? [browserPath, vscodePath] : [base]
  for (const file of paths) await requireNewFile(file)
  if (client !== 'vscode') {
    await requireNewFile(browserPath.replace(/\.webm$/i, '.json'))
    await drivers.browser(browserPath, args)
  }
  if (client !== 'browser') {
    console.log('VS Code capture: manual sharing consent, visible prompt entry, submission and tool expansion are required. No native UI automation is claimed.')
    await drivers.vscode(vscodePath)
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  await runDemos(parseArguments(process.argv.slice(2)))
}
