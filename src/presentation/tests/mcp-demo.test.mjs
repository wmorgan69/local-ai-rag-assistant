import assert from 'node:assert/strict'
import { mkdtemp, rmdir, unlink, writeFile } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { chromium } from 'playwright'
import { assertCaptureViewport, createDemoPage, finalizeBrowser, parseArguments, pinImage, playScenario, query, recordWithDeadline, runDemos } from '../../../docs/videos/mcp/record-mcp-demo.mjs'

const repositories = {
  repositories: [{ repository_id: 'approved-id', label: 'example/public', availability: 'available', index_status: 'current' }],
}
const result = {
  method: 'semantic',
  sources: [{
    repository_label: 'example/public', path: 'src/ui.tsx', start_line: 1, end_line: 3,
    excerpt: 'The UI uses React with strict TypeScript and Material UI.\n<img src=x onerror=alert(1)>',
  }],
}

test('discovery is user-triggered, prevents duplicate calls and can be retried after failure', async () => {
  const browser = await chromium.launch()
  let release
  let calls = 0
  try {
    const page = await createDemoPage(browser, async tool => {
      assert.equal(tool, 'list_repositories')
      calls += 1
      if (calls === 1) {
        await new Promise(resolve => { release = resolve })
        throw new Error('MCP unavailable')
      }
      return repositories
    })
    const discover = page.getByRole('button', { name: 'Discover repositories' })
    assert.equal(calls, 0)
    assert.equal(await page.getByLabel('Question', { exact: true }).isDisabled(), true)
    assert.equal(await page.locator('#repositories').isHidden(), true)
    await discover.click()
    await page.waitForFunction(() => document.querySelector('#repository-status').textContent.includes('Calling'))
    assert.equal(calls, 1)
    assert.equal(await discover.isDisabled(), true)
    release()
    await page.locator('#error').waitFor({ state: 'visible' })
    assert.equal(await discover.isEnabled(), true)
    assert.equal(await page.locator('#repositories').isHidden(), true)
    await discover.click()
    await page.waitForFunction(() => document.querySelector('#search-status').textContent.includes('Ready.'))
    assert.equal(calls, 2)
    assert.equal(await page.locator('#error').isHidden(), true)
    assert.equal(await page.locator('#repositories').getAttribute('open'), '')
    assert.equal(await page.getByLabel('Question', { exact: true }).isEnabled(), true)
  } finally {
    await browser.close()
  }
})

test('browser enters the exact question, expands returned evidence and renders source as text', async () => {
  const browser = await chromium.launch()
  const calls = []
  try {
    const page = await createDemoPage(browser, async (tool, input) => {
      calls.push({ tool, input })
      if (tool === 'search_repositories') {
        assert.equal(await page.getByLabel('Question', { exact: true }).inputValue(), query)
      }
      return tool === 'list_repositories' ? repositories : result
    })
    await playScenario(page)
    assert.deepEqual(calls, [
      { tool: 'list_repositories', input: {} },
      { tool: 'search_repositories', input: { query, repository_id: 'approved-id', method: 'semantic' } },
    ])
    for (const selector of ['#repositories', '#search-call', '#sources details']) {
      assert.equal(await page.locator(selector).getAttribute('open'), '')
    }
    assert.match(await page.locator('#sources pre').innerText(), /<img src=x/)
    assert.equal(await page.locator('#sources img').count(), 0)
    assert.equal(await page.locator('#next-step').isVisible(), true)
    await page.setViewportSize({ width: 390, height: 844 })
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    await assert.rejects(page.evaluate(() => callMcpTool('search_repositories', {
      query: 'unapproved question', repository_id: 'approved-id', method: 'semantic',
    })), /approved exact question/)
    await assert.rejects(page.evaluate(() => callMcpTool('search_repositories', {
      query: 'What UI frameworks are used?', repository_id: 'approved-id', method: 'keyword',
    })), /semantic method/)
    await assert.rejects(page.evaluate(() => callMcpTool('run_command', {})), /approved exact question/)
    assert.equal(calls.length, 2)
    await page.close()
  } finally {
    await browser.close()
  }
})

test('browser surfaces stale discovery, transport failure and bad citations without success output', async () => {
  const browser = await chromium.launch()
  try {
    for (const failure of ['stale', 'transport', 'citation', 'empty', 'method']) {
      const page = await createDemoPage(browser, async tool => {
        if (tool === 'list_repositories') {
          return failure === 'stale' ? {
            repositories: [{ ...repositories.repositories[0], index_status: 'stale' }],
          } : repositories
        }
        if (failure === 'transport') throw new Error('MCP unavailable')
        return {
          ...result,
          method: failure === 'method' ? 'keyword' : 'semantic',
          sources: failure === 'empty' ? [] : [{
            ...result.sources[0], start_line: failure === 'citation' ? 0 : 1,
          }],
        }
      })
      await assert.rejects(playScenario(page), /MCP request failed/)
      assert.equal(await page.locator('#results').isHidden(), true)
      assert.equal(await page.locator('#next-step').isHidden(), true)
      assert.equal(await page.locator('#error').isVisible(), true)
      await page.close()
    }
  } finally {
    await browser.close()
  }
})

test('both mode selects distinct files, preflights outputs and stops if the first recording fails', async () => {
  const directory = await mkdtemp(path.join(os.tmpdir(), 'repo-rag-demo-test-'))
  const output = path.join(directory, 'demo.webm')
  const calls = []
  const drivers = {
    browser: async (file, args) => calls.push(['browser', file, args]),
    vscode: async file => calls.push(['vscode', file]),
  }
  try {
    const options = parseArguments(['both', output, '--repository-url', 'https://github.com/example/public.git'])
    await runDemos(options, drivers)
    assert.deepEqual(calls.map(call => [call[0], path.basename(call[1])]), [
      ['browser', 'demo-browser.webm'], ['vscode', 'demo-vscode.webm'],
    ])
    calls.length = 0
    await assert.rejects(runDemos(options, {
      ...drivers, browser: async () => { throw new Error('recording failed') },
    }), /recording failed/)
    assert.equal(calls.length, 0)
    const existing = path.join(directory, 'demo-vscode.webm')
    await writeFile(existing, 'preserve')
    try {
      await assert.rejects(runDemos(options, drivers), /overwrite/)
      assert.equal(calls.length, 0)
    } finally {
      await unlink(existing)
    }
    for (const args of [
      ['browser', output], ['both', output, '--repository-url'], ['other', output],
      ['browser', output, '--repository-url', 'url', '--vscode-config', 'file'],
    ]) {
      assert.throws(() => parseArguments(args), /Usage/)
    }
  } finally {
    await rmdir(directory)
  }
})

test('one immutable image is retained instead of forwarding the mutable input tag', async () => {
  const image = `sha256:${'a'.repeat(64)}`
  const calls = []
  const pinned = await pinImage(['--repository-url', 'approved', '--image', 'repo-mcp:local'], async args => {
    calls.push(args)
    return `${image}\n`
  })
  assert.equal(calls.length, 1)
  assert.equal(calls[0].at(-1), '--browser-image')
  assert.deepEqual(pinned.args, ['--repository-url', 'approved', '--image', image])
  await assert.rejects(pinImage([], async () => 'mutable-tag'), /immutable/)
})

test('capture deadline stops even a stuck scenario and cleanup preserves all failures', async () => {
  let stopped = 0
  let cancelScenario
  let settled = false
  await assert.rejects(recordWithDeadline({
    screencast: { stop: async () => { stopped += 1 } },
    close: async () => { cancelScenario(new Error('Page closed')) },
  }, async () => {
    try {
      await new Promise((_, reject) => { cancelScenario = reject })
    } finally {
      settled = true
    }
  }, 10), error => {
    assert.match(error.errors[0].message, /deadline/)
    return true
  })
  assert.equal(stopped, 1)
  assert.equal(settled, true)
  await assert.rejects(recordWithDeadline({
    evaluate: async () => false,
    screencast: { stop: async () => { stopped += 1 } },
    close: async () => {},
  }, () => new Promise(() => {}), 1000, true), error => {
    assert.match(error.errors[0].message, /hidden or changed viewport/)
    return true
  })
  assert.equal(stopped, 2)
  let evaluations = 0
  let cancelEvaluation
  await assert.rejects(recordWithDeadline({
    evaluate: async () => {
      evaluations += 1
      if (evaluations === 1) return true
      return new Promise((_, reject) => { cancelEvaluation = reject })
    },
    screencast: { stop: async () => { stopped += 1 } },
    close: async () => { cancelEvaluation(new Error('Page closed')) },
  }, async () => {}, 10, true), error => {
    assert.match(error.errors[0].message, /deadline/)
    return true
  })
  assert.equal(stopped, 3)
  const errors = [new Error('original scenario failure')]
  let browserClosed = false
  await finalizeBrowser({
    writeFile: async () => { throw new Error('evidence write failed') },
    close: async () => { throw new Error('evidence close failed') },
  }, { close: async () => { browserClosed = true } }, {}, errors)
  assert.equal(browserClosed, true)
  assert.deepEqual(errors.map(error => error.message), [
    'original scenario failure', 'evidence write failed', 'evidence close failed',
  ])
  let evidence
  await finalizeBrowser({
    writeFile: async value => { evidence = JSON.parse(value) },
    close: async () => {},
  }, { close: async () => { throw new Error('browser close failed') } }, {}, [])
  assert.equal(evidence.complete, false)
})

test('capture guard remembers an interruption even after the viewport is restored', async () => {
  const browser = await chromium.launch({ headless: true })
  try {
    const page = await browser.newPage({ viewport: { width: 1024, height: 640 } })
    await assertCaptureViewport(page, true)
    await page.setViewportSize({ width: 640, height: 640 })
    await page.waitForFunction(() => window.__mcpCaptureInterrupted)
    await page.setViewportSize({ width: 1024, height: 640 })
    await assert.rejects(assertCaptureViewport(page), /hidden or changed viewport/)
  } finally {
    await browser.close()
  }
})

test('deadline settles Playwright actions before they can start another worker', async () => {
  const browser = await chromium.launch({ headless: true })
  try {
    const page = await browser.newPage()
    let workersStarted = 0
    let settled = false
    await assert.rejects(recordWithDeadline({
      screencast: { stop: async () => {} },
      close: () => page.close(),
    }, async () => {
      try {
        await page.waitForTimeout(1000)
        workersStarted += 1
      } finally {
        settled = true
      }
    }, 10), /Recording failed/)
    assert.equal(settled, true)
    assert.equal(workersStarted, 0)
  } finally {
    await browser.close()
  }
})
