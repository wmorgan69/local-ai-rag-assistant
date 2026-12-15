import assert from 'node:assert/strict'
import { mkdtemp, readFile, realpath, rmdir, unlink, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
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
      recordAndPublish({}, path.join(dir, 'not-created.webm'), 90001),
      /between 1 and 90 seconds/,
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

test('capture allows a 90-second walkthrough but rejects longer or invalid durations', async () => {
  const context = { module: { exports: {} } }
  const source = await readFile(new URL('../../../docs/videos/mcp/vscode/record-vscode-window-share.js', import.meta.url), 'utf8')
  runInNewContext(source, context)
  const record = context.module.exports
  const hiddenPage = { evaluate: async () => 'hidden' }
  await assert.rejects(record(hiddenPage, 'capture.webm', 55000), /preview page must be visible/)
  await assert.rejects(record(hiddenPage, 'capture.webm', 90000), /preview page must be visible/)
  for (const duration of [90001, NaN, Infinity, 999, 1000.5]) {
    await assert.rejects(record(hiddenPage, 'capture.webm', duration), /between 1 and 90 seconds/)
  }
  await assert.rejects(recordVscodeDemo('unused.webm', 91), /55- or 90-second/)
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
