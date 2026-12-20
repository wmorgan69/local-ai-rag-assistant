import { createServer } from 'node:http'
import { constants } from 'node:fs'
import { copyFile, lstat, mkdtemp, readFile, realpath, rmdir, unlink } from 'node:fs/promises'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const repositoryRoot = fileURLToPath(new URL('../../../..', import.meta.url))
const require = createRequire(path.join(repositoryRoot, 'apps', 'presentation', 'package.json'))
const { chromium } = require('playwright')
const record = createRequire(import.meta.url)('./record-vscode-window-share.js')

export async function requireExternalDirectory(directory) {
  const resolved = await realpath(directory)
  const root = await realpath(repositoryRoot)
  const relative = path.relative(root, resolved)
  if (relative === '' || (!relative.startsWith(`..${path.sep}`) && relative !== '..' && !path.isAbsolute(relative))) {
    throw new Error('Recording and temporary directories must be outside the repository.')
  }
  return resolved
}

export async function validateVideoPath(videoPath) {
  if (!videoPath || !path.isAbsolute(videoPath) || path.extname(videoPath).toLowerCase() !== '.webm') {
    throw new Error('Provide an absolute path to a new .webm file outside the repository.')
  }
  const parent = await requireExternalDirectory(path.dirname(videoPath))
  return path.join(parent, path.basename(videoPath))
}

export async function startPreviewServer() {
  const files = new Map()
  for (const [name, type] of [
    ['vscode-window-share.html', 'text/html'],
    ['vscode-window-share.md', 'text/plain'],
    ['record-vscode-window-share.js', 'text/plain'],
  ]) {
    const source = name.endsWith('.md') ? new URL(`../../${name}`, import.meta.url) : new URL(name, import.meta.url)
    files.set(`/${name}`, { content: await readFile(source), type })
  }
  const server = createServer((request, response) => {
    const file = files.get(request.url)
    if (request.method !== 'GET' || !file) {
      response.writeHead(404).end()
      return
    }
    response.writeHead(200, {
      'Content-Type': `${file.type}; charset=utf-8`,
      'X-Content-Type-Options': 'nosniff',
      'Cache-Control': 'no-store',
    })
    response.end(file.content)
  })
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  return server
}

export async function installRecordingControl(page, durationSeconds = 55) {
  await page.evaluate((durationSeconds) => {
    const review = document.querySelector('#content-reviewed')
    const button = document.createElement('button')
    button.id = 'start-recording'
    button.type = 'button'
    button.textContent = `Start ${durationSeconds}-second recording`
    button.disabled = true
    review.addEventListener('change', () => { button.disabled = !review.checked })
    button.addEventListener('click', () => {
      if (review.checked) {
        button.disabled = true
        document.body.classList.add('recording')
        button.dataset.started = 'true'
      }
    })
    document.querySelector('#share-status').insertAdjacentElement('afterend', button)
  }, durationSeconds)
}

export async function publishVideo(temporaryPath, videoPath) {
  if (await requireExternalDirectory(path.dirname(videoPath)) !== path.dirname(videoPath)) {
    throw new Error('The output directory changed during recording.')
  }
  await copyFile(temporaryPath, videoPath, constants.COPYFILE_EXCL)
}

export async function recordAndPublish(page, videoPath, recordingDurationMs = 55000, chapterTitle) {
  const temporaryRoot = await requireExternalDirectory(os.tmpdir())
  const directory = await mkdtemp(path.join(temporaryRoot, 'repo-rag-vscode-'))
  const temporaryPath = path.join(directory, 'capture.webm')
  let recordingError
  try {
    await record(page, temporaryPath, recordingDurationMs, chapterTitle)
  } catch (error) {
    recordingError = error
  }
  try {
    await lstat(temporaryPath)
  } catch (error) {
    if (error.code !== 'ENOENT') throw error
    await rmdir(directory)
    if (recordingError) throw recordingError
    throw new Error('Recording did not produce a video.', { cause: error })
  }
  try {
    await publishVideo(temporaryPath, videoPath)
  } catch (error) {
    console.error(`Recording could not be saved to the requested path. Inspect ${directory} for any partial video.`)
    if (recordingError) {
      throw new AggregateError([recordingError, error], 'Recording and publication both failed.')
    }
    throw error
  }
  await unlink(temporaryPath)
  await rmdir(directory)
  if (recordingError) throw recordingError
}

export async function recordVscodeDemo(output, durationSeconds = 55) {
  if (![55, 90, 120, 180].includes(durationSeconds)) {
    throw new Error('Choose a 55-, 90-, 120- or 180-second recording.')
  }
  const videoPath = await validateVideoPath(output)
  const server = await startPreviewServer()
  let browser
  try {
    browser = await chromium.launch({ headless: false })
    const page = await browser.newPage({ viewport: { width: 1280, height: 900 } })
    const address = server.address()
    if (!address || typeof address === 'string') {
      throw new Error('Unable to determine the local preview server port.')
    }
    await page.goto(`http://127.0.0.1:${address.port}/vscode-window-share.html`)
    await installRecordingControl(page, durationSeconds)
    console.log('Use the MCP configuration generated by docs/videos/mcp/run-mcp-showcase.py against the running app data.')
    console.log('Select the approved public-repository VS Code window and check the content-review box.')
    console.log(`Leave Chat Input empty. After confirmation, press Start ${durationSeconds}-second recording.`)
    console.log('Visibly type "What UI frameworks are used?" and send it once with the approved MCP instructions; expand list_repositories and search_repositories, then show source excerpts, paths, line ranges and the answer.')
    await page.waitForFunction(
      () => document.querySelector('#start-recording')?.dataset.started === 'true',
      null,
      { timeout: 0 },
    )
    console.log(`Recording to ${videoPath}`)
    await recordAndPublish(page, videoPath, durationSeconds * 1000)
    console.log('Recording finished. Review the entire video before sharing it.')
  } finally {
    try {
      if (browser) await browser.close()
    } finally {
      await new Promise((resolve, reject) => server.close((error) => error ? reject(error) : resolve()))
    }
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  if (process.argv.length !== 3 && process.argv.length !== 4) {
    throw new Error('Usage: node record-vscode-external.mjs <absolute-new-video.webm> [55|90|120|180]')
  }
  await recordVscodeDemo(process.argv[2], process.argv[3] === undefined ? 55 : Number(process.argv[3]))
}
