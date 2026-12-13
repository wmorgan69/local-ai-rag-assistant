import assert from 'node:assert/strict'
import { readFile, unlink, writeFile } from 'node:fs/promises'
import { spawnSync } from 'node:child_process'
import test from 'node:test'
import { runInNewContext } from 'node:vm'

test('built site loads local assets and initializes slide navigation', async () => {
  const html = await readFile('site/index.html', 'utf8')
  assert.match(html, /Git Repository local AI and RAG Assistant/)
  assert.match(html, /## 1\. Purpose/)
  assert.match(html, /## 2\. How RAG works/)
  assert.match(html, /## 3\. Local Docker composition/)
  assert.match(html, /## 5\. UI: repository readiness/)
  assert.match(html, /## 6\. UI: asking a question/)
  assert.doesNotMatch(html, /Actual local capture of the example repository's ready state/)
  assert.doesNotMatch(html, /## 12\./)
  assert.match(html, /!\[Desktop UI overview\]\(ui-desktop\.png\)/)
  assert.match(html, /!\[Question form in the local app\]\(ui-question-panel\.png\)/)
  assert.match(html, /## 4\. Configure `\.env`/)
  assert.match(html, /REPOSITORY_URL=https:\/\/github\.com\/wmorgan69\/light-controller-simulator\.git/)
  assert.match(html, /OLLAMA_MODEL=mimo-v2\.6:9b/)
  assert.match(html, /OLLAMA_MODELS=qwen2\.5-coder,llama3\.1:8b,qwen3\.5:9b-q4_K_M,phi4,qwen3:8b,ministral-3:8b/)
  assert.match(html, /HF_HUB_OFFLINE=0/)
  assert.match(html, /### 4\.1 Start the app[\s\S]*?bash deploy\/docker-dev-start\.sh --git/)
  assert.match(html, /\nUse a local `REPOSITORY_PATH` instead of `REPOSITORY_URL` for local mode\./)
  assert.match(html, /&lt;!-- \.element: class="startup-command" --&gt;/)
  assert.match(html, /Sync the managed clone first \(see 4\.2 and `deploy\/readme-docker\.md`\)/)
  assert.match(html, /### 4\.2 Sync the example repository/)
  assert.match(html, /docker compose "\$\{compose\[@\]\}" run --rm --no-deps repository-sync/)
  assert.match(html, /first run `docker compose "\$\{compose\[@\]\}" stop app`, then sync again and restart/)
  assert.doesNotMatch(html, /Never put credentials in the slide deck/)
  assert.match(html, /pulls configured models only if they are missing/)
  assert.match(html, /lists models configured in `\.env`/)
  assert.doesNotMatch(html, /ollama pull/)
  assert.match(html, /!\[RAG indexing and question-answer flow\]\(rag-flow\.svg\)/)
  assert.match(html, /!\[Local Docker Compose architecture\]\(docker-compose\.svg\)/)
  assert.match(html, /data-separator-vertical=/)
  assert.match(html, /\r?\n--\r?\n/)
  assert.match(html, /bash deploy\/docker-dev-start\.sh --git/)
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
  assert.match(await readFile('site/rag-flow.svg', 'utf8'), /Read-only repository/)
  assert.match(await readFile('site/docker-compose.svg', 'utf8'), /private/)
  assert.ok((await readFile('site/ui-desktop.png')).length > 0)
  for (const asset of ['rag-flow.svg', 'docker-compose.svg']) {
    assert.deepEqual(await readFile(`site/${asset}`), await readFile(`../../docs/diagrams/${asset}`))
  }
  for (const asset of ['ui-desktop.png', 'ui-question-panel.png']) {
    assert.deepEqual(await readFile(`site/${asset}`), await readFile(`../../docs/screenshots/${asset}`))
  }
  assert.ok((await readFile('site/ui-question-panel.png')).length > 0)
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

test('build refuses to publish unexpected files without deleting them', async () => {
  const unexpected = 'site/unexpected-test-file'
  await writeFile(unexpected, 'preserve', { flag: 'wx' })
  try {
    const result = spawnSync(process.execPath, ['dist/build-slides.js'], { encoding: 'utf8' })
    assert.notEqual(result.status, 0)
    assert.match(result.stderr, /Unexpected item/)
    assert.equal(await readFile(unexpected, 'utf8'), 'preserve')
  } finally {
    await unlink(unexpected)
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
