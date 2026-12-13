// Paste this entire script into the VS Code Integrated Browser's runPlaywrightCode
// tool with a visible page open at http://localhost:8501/. Change the path below
// if the workspace is elsewhere. The output file is overwritten.
// Prerequisites: the public simulator is indexed, mimo-v2.6:9b is loaded, and
// the answer area is clear. Verify the repository revision and citations separately.
const videoPath = 'C:\\Users\\wmorg\\Documents\\vscode\\rag\\docs\\videos\\search-modes-demo.webm';
const question = 'what UI frameworks are used?';
const modes = ['Semantic', 'Keyword', 'Hybrid', 'Iterative'];
const results = [];

if (await page.evaluate(() => document.visibilityState) !== 'visible') {
  throw new Error('The browser page must be visible.');
}
if (await page.getByRole('combobox', { name: 'Repository' }).inputValue() !== 'wmorgan69/light-controller-simulator') {
  throw new Error('Select the approved public simulator repository.');
}
if (await page.getByRole('combobox', { name: 'Answer model' }).inputValue() !== 'mimo-v2.6:9b') {
  throw new Error('Select and load mimo-v2.6:9b.');
}
if (await page.getByRole('button', { name: 'Clear answer' }).isVisible()) {
  throw new Error('Clear the previous answer before recording.');
}
const viewport = await page.evaluate(() => ({ width: innerWidth, height: innerHeight }));
const even = value => Math.max(2, Math.floor(value / 2) * 2);
const scale = Math.min(1, 1280 / viewport.width);
await page.screencast.start({
  path: videoPath,
  size: { width: even(viewport.width * scale), height: even(viewport.height * scale) },
});
try {
  await page.screencast.showActions();
  await page.evaluate(() => {
    const title = document.createElement('div');
    title.id = 'rag-demo-title';
    title.style.cssText = 'position:fixed;inset:0;z-index:2147483647;display:flex;align-items:center;justify-content:center;background:#081526;color:#f4f8ff;font-family:Arial,sans-serif;text-align:center';
    title.innerHTML = '<div><p style="font-size:20px;letter-spacing:3px;color:#84c7ff">LOCAL AI AND RAG</p><h1 style="font-size:56px;margin:20px 0">Repository Assistant</h1><p style="font-size:30px;margin:0 0 42px">Search modes demo</p><p style="font-size:21px;color:#bfd6ec">NVIDIA RTX 2000 Ada Laptop GPU - 8 GB</p></div>';
    document.body.appendChild(title);
  });
  await page.waitForTimeout(3000);
  await page.evaluate(() => document.getElementById('rag-demo-title').remove());
  for (const mode of modes) {
    await page.getByRole('combobox', { name: 'Search method' }).click();
    await page.screencast.showChapter(`${mode} search`);
    await page.getByRole('option', { name: mode, exact: true }).click();
    await page.getByRole('textbox', { name: 'Question' }).fill(question);
    await page.getByRole('button', { name: 'Ask', exact: true }).click();
    await page.waitForFunction(
      () => document.body.innerText.includes('Clear answer') ||
        document.body.innerText.includes('Could not answer the question.'),
      null,
      { timeout: 120000 },
    );
    if (!await page.getByRole('button', { name: 'Clear answer' }).isVisible()) {
      throw new Error(`${mode} did not produce an answer: ${await page.locator('main').innerText()}`);
    }
    const heading = page.getByRole('heading', { name: /^(Answer|Evidence status)$/ });
    await heading.waitFor({ timeout: 15000 });
    await heading.evaluate(element => element.scrollIntoView({ block: 'start', behavior: 'smooth' }));
    await page.waitForTimeout(1200);
    for (const label of ['Search details', 'Supporting evidence']) {
      const detail = page.locator('details').filter({ hasText: label });
      await detail.evaluateAll(elements => {
        for (const element of elements) element.open = true;
      });
    }
    await page.waitForTimeout(500);
    if (mode === 'Iterative') {
      const searchDetails = page.locator('details').filter({ hasText: 'Search details' }).first();
      await searchDetails.evaluate(element => {
        element.open = true;
        element.scrollIntoView({ block: 'start', behavior: 'smooth' });
      });
      await page.waitForTimeout(3500);
    }
    const sourcesHeading = page.getByRole('heading', { name: 'Retrieved sources', exact: true });
    await sourcesHeading.evaluate(element => element.scrollIntoView({ block: 'start', behavior: 'smooth' }));
    await page.waitForTimeout(1800);
    let sourceCards = page.locator('details').filter({
      hasText: 'wmorgan69/light-controller-simulator',
    });
    let sourceCount = await sourceCards.count();
    if (sourceCount === 0) {
      sourceCards = page.getByRole('group').filter({
        hasText: 'wmorgan69/light-controller-simulator',
      });
      sourceCount = await sourceCards.count();
    }
    await sourceCards.evaluateAll(elements => {
      for (const element of elements) {
        if (element.tagName === 'DETAILS') element.open = false;
      }
    });
    const mainText = await page.locator('main').innerText();
    const answerText = mainText.split(/Retrieved sources/i)[0];
    const citedNumbers = [...new Set(
      [...answerText.matchAll(/\[(\d+)\]/g)].map(match => Number(match[1]))
    )].sort((left, right) => left - right);
    const cardsToOpen = citedNumbers.length
      ? citedNumbers
          .filter(number => number >= 1 && number <= sourceCount)
          .map(number => number - 1)
      : [];
    for (const index of cardsToOpen) {
      const card = sourceCards.nth(index);
      await card.evaluate(element => {
        if (element.tagName === 'DETAILS') element.open = true;
        element.scrollIntoView({ block: 'start', behavior: 'smooth' });
      });
      await page.waitForTimeout(2200);
    }
    await page.evaluate(() => window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' }));
    await page.waitForTimeout(1800);
    results.push({ mode, text: await page.locator('main').innerText() });
    await page.getByRole('button', { name: 'Clear answer' }).click();
    await page.waitForFunction(
      () => !document.body.innerText.includes('Clear answer'),
      null,
      { timeout: 15000 },
    );
  }
} finally {
  try {
    await page.evaluate(() => document.getElementById('rag-demo-title')?.remove());
  } finally {
    await page.screencast.stop();
  }
}
return { viewport, videoPath, results };
