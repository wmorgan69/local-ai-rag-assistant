import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { mkdtemp, readFile, realpath, rmdir, unlink, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import { runInNewContext } from 'node:vm'
import { installRecordingControl, publishVideo, recordAndPublish, recordVscodeDemo, requireExternalDirectory, startPreviewServer, validateVideoPath } from '../../../docs/videos/mcp/vscode/record-vscode-external.mjs'

test('recordings require a new absolute webm outside the repository', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'repo-rag-recording-'))
  const file = path.join(dir, 'demo.webm')
  const temporary = path.join(dir, 'capture.webm')
  const saved = path.join(dir, 'saved.webm')
  await writeFile(file, 'existing video')
  await writeFile(temporary, 'new video')
  try {
    await assert.rejects(validateVideoPath('demo.webm'), /absolute path/)
    await assert.rejects(validateVideoPath(path.join(process.cwd(), 'demo.webm')), /outside the repository/)
    await assert.rejects(requireExternalDirectory(process.cwd()), /outside the repository/)
    assert.equal(await validateVideoPath(file), path.join(await realpath(dir), 'demo.webm'))
    await assert.rejects(publishVideo(temporary, file), { code: 'EEXIST' })
    assert.equal(await readFile(file, 'utf8'), 'existing video')
    await publishVideo(temporary, saved)
    assert.equal(await readFile(saved, 'utf8'), 'new video')
    await assert.rejects(
      recordAndPublish({ evaluate: async () => 'hidden' }, path.join(dir, 'not-created.webm')),
      /preview page must be visible/,
    )
    await assert.rejects(
      recordAndPublish({}, path.join(dir, 'not-created.webm'), 180001),
      /between 1 and 180 seconds/,
    )
  } finally {
    await unlink(file)
    await unlink(temporary)
    await unlink(saved).catch(error => {
      if (error.code !== 'ENOENT') throw error
    })
    await rmdir(dir)
  }
})

test('preview server binds locally and refuses unrelated files', async () => {
  const server = await startPreviewServer()
  try {
    const address = server.address()
    assert.equal(address.address, '127.0.0.1')
    const base = `http://127.0.0.1:${address.port}`
    const response = await fetch(`${base}/vscode-window-share.html`)
    assert.equal(response.status, 200)
    assert.match(await response.text(), /Start window sharing/)
    assert.equal((await fetch(`${base}/../README.md`)).status, 404)
  } finally {
    await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()))
  }
})

test('Ollama runner resolves from another working directory and rejects unsafe output before capture', () => {
  const script = fileURLToPath(new URL('../../../docs/videos/vs-ollama/record-ollama-vscode.mjs', import.meta.url))
  const internalOutput = fileURLToPath(new URL('../../../docs/videos/vs-ollama/unpublished.webm', import.meta.url))
  for (const [args, expected] of [
    [['install', internalOutput], /outside the repository/],
    [['constructor', path.join(os.tmpdir(), 'unpublished.webm')], /Usage:/],
    [['install'], /Usage:/],
  ]) {
    const result = spawnSync(process.execPath, [script, ...args], { cwd: os.tmpdir(), encoding: 'utf8' })
    assert.equal(result.error, undefined)
    assert.equal(result.status, 1)
    assert.match(result.stderr, expected)
  }
})

test('capture allows a 180-second walkthrough but rejects longer or invalid durations', async () => {
  const context = { module: { exports: {} } }
  const source = await readFile(new URL('../../../docs/videos/mcp/vscode/record-vscode-window-share.js', import.meta.url), 'utf8')
  runInNewContext(source, context)
  const record = context.module.exports
  const hiddenPage = { evaluate: async () => 'hidden' }
  await assert.rejects(record(hiddenPage, 'capture.webm', 55000), /preview page must be visible/)
  await assert.rejects(record(hiddenPage, 'capture.webm', 90000), /preview page must be visible/)
  await assert.rejects(record(hiddenPage, 'capture.webm', 120000), /preview page must be visible/)
  await assert.rejects(record(hiddenPage, 'capture.webm', 180000), /preview page must be visible/)
  for (const duration of [180001, NaN, Infinity, 999, 1000.5]) {
    await assert.rejects(record(hiddenPage, 'capture.webm', duration), /between 1 and 180 seconds/)
  }
  await assert.rejects(recordVscodeDemo('unused.webm', 180), /absolute path/)
  await assert.rejects(recordVscodeDemo('unused.webm', 181), /55-, 90-, 120- or 180-second/)
})

test('recording requires confirmation and a separate start action', async () => {
  const review = { checked: false, addEventListener: (name, handler) => { review[name] = handler } }
  const button = { dataset: {}, addEventListener: (name, handler) => { button[name] = handler } }
  const status = { insertAdjacentElement: (_, element) => { assert.equal(element, button) } }
  const classes = new Set()
  const document = {
    body: { classList: { add: name => classes.add(name) } },
    createElement: () => button,
    querySelector: selector => selector === '#content-reviewed' ? review : status,
  }
  await installRecordingControl({
    evaluate: (callback, argument) => runInNewContext(`(${callback.toString()})`, { document })(argument),
  }, 90)
  assert.equal(button.textContent, 'Start 90-second recording')
  assert.equal(button.disabled, true)
  button.click()
  assert.equal(button.dataset.started, undefined)
  assert.equal(classes.has('recording'), false)
  review.checked = true
  review.change()
  assert.equal(button.disabled, false)
  assert.equal(button.dataset.started, undefined)
  button.click()
  assert.equal(button.dataset.started, 'true')
  assert.equal(button.disabled, true)
  assert.equal(classes.has('recording'), true)
})

test('capture forwards the scenario title and finalizes the recording', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'repo-rag-recording-title-'))
  const output = path.join(dir, 'demo.webm')
  const evaluations = ['visible', { width: 1280, height: 900 }, undefined, false, 'visible', false]
  let previewReads = 0
  const chapters = []
  let stopped = false
  const page = {
    evaluate: async () => evaluations.shift(),
    locator: selector => selector === '#content-reviewed'
      ? { isChecked: async () => true }
      : {
          evaluate: async () => ++previewReads === 1
            ? { active: true, readyState: 2, width: 1280, height: 900, trackState: 'live', trackId: 'approved', displaySurface: 'window' }
            : true,
        },
    screencast: {
      start: async ({ path: file }) => writeFile(file, 'unit test capture'),
      showActions: async () => {},
      showChapter: async title => { chapters.push(title) },
      stop: async () => { stopped = true },
    },
  }
  try {
    await recordAndPublish(page, output, 1000, 'Ollama extension installation')
    assert.deepEqual(chapters, ['Ollama extension installation'])
    assert.equal(stopped, true)
    assert.equal(await readFile(output, 'utf8'), 'unit test capture')
  } finally {
    await unlink(output).catch(error => {
      if (error.code !== 'ENOENT') throw error
    })
    await rmdir(dir)
  }
})
