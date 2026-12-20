const url = 'http://127.0.0.1:4173/'
const outputPath = 'docs/videos/presentation.webm'
const slides = [
  { index: 0, heading: 'Git Repository local AI and RAG Assistant', pause: 1800 },
  { index: 1, heading: 'Learning RAG through a repository explorer', pause: 1800 },
  { index: 2, heading: 'How RAG works', zoom: true, zoomPause: 2600, pause: 500 },
  {
    index: 3,
    heading: 'Local Docker composition',
    zoom: true,
    zoomSteps: 2,
    overviewPause: 1000,
    focusPans: [
      { right: 0, bottom: 0, pause: 1400 },
      { right: 0, bottom: 0.84, pause: 2200 },
      { right: 1, bottom: 0.84, pause: 2200 },
    ],
    pause: 500,
  },
  { index: 4, heading: 'Read-only MCP retrieval', zoom: true, zoomPause: 2600, pause: 500 },
  { index: 5, heading: 'Optional VS Code Ollama integration', zoom: true, zoomPause: 2600, pause: 500 },
  { index: 6, heading: 'Configure .env', pause: 1200 },
  { index: 7, heading: 'Start the app', pause: 1500 },
  {
    index: 8,
    heading: 'Streamlit UI: repository readiness',
    introPause: 2200,
    zoom: true,
    zoomSteps: 1,
    focusPans: [
      { right: false, bottom: true, pause: 2200 },
    ],
    pause: 2000,
  },
  { index: 9, heading: 'Try it', pause: 1200 },
  { index: 10, heading: 'Building with coding agents', pause: 1200 },
  { index: 11, heading: 'Limitations and safe use', pause: 1500 },
]

await page.goto(url)
await page.waitForLoadState('domcontentloaded')
await page.waitForFunction(() => window.Reveal?.isReady())
const viewport = await page.evaluate(() => ({
  width: innerWidth,
  height: innerHeight,
  visible: document.visibilityState === 'visible',
}))
if (!viewport.visible) throw new Error('The slideshow page is not visible.')
const originalViewport = { width: viewport.width, height: viewport.height }
await page.setViewportSize({ width: 1280, height: 720 })
await page.evaluate(() => {
  window.Reveal.configure({ width: 1280, height: 720, margin: 0.04, transition: 'none' })
  window.Reveal.slide(0)
})
await page.waitForFunction(() => window.Reveal.getIndices().h === 0)
await page.evaluate(token => {
  document.querySelectorAll('.reveal .slides .slide-image img').forEach(image => {
    const source = new URL(image.src)
    source.searchParams.set('recording', token)
    image.src = source.href
  })
}, String(Date.now()))
await page.waitForFunction(() => [...document.querySelectorAll('.reveal .slides .slide-image img')]
  .every(image => image.complete && image.naturalWidth > 0), null, { timeout: 10000 })
await page.waitForTimeout(250)
const recordingViewport = await page.evaluate(() => ({
  width: innerWidth,
  height: innerHeight,
  visible: document.visibilityState === 'visible',
}))
if (!recordingViewport.visible) throw new Error('The resized slideshow page is not visible.')
const even = value => Math.max(2, Math.floor(value / 2) * 2)
const scale = Math.min(1, 1280 / recordingViewport.width)
let recordingStarted = false
try {
  await page.screencast.start({
    path: outputPath,
    size: { width: even(recordingViewport.width * scale), height: even(recordingViewport.height * scale) },
  })
  recordingStarted = true
  for (const slide of slides) {
    const current = await page.evaluate(() => {
      const active = window.Reveal.getCurrentSlide()
      return {
        index: window.Reveal.getIndices().h,
        heading: active?.querySelector('h1, h2')?.innerText ?? '',
      }
    })
    if (current.index !== slide.index || current.heading !== slide.heading) {
      throw new Error(`Expected slide ${slide.index} "${slide.heading}", got ${current.index} "${current.heading}".`)
    }
    if (slide.introPause) await page.waitForTimeout(slide.introPause)
    if (slide.zoom) {
      const imageButton = page.locator('.reveal .slides > section.present .slide-image')
      if (await imageButton.count() !== 1) throw new Error(`Expected one zoomable image on slide ${slide.index}.`)
      await imageButton.evaluate(button => button.click())
      const viewer = page.getByRole('dialog', { name: 'Slide image viewer' })
      await viewer.waitFor({ state: 'visible' })
      await page.waitForFunction(() => {
        const image = document.querySelector('.image-viewer img')
        return image?.complete && image.naturalWidth > 0
      }, null, { timeout: 5000 })
      if (slide.overviewPause) await page.waitForTimeout(slide.overviewPause)
      if (slide.zoomSteps) {
        await viewer.getByRole('button', { name: 'Zoom in' }).evaluate(button => button.click())
        for (let step = 1; step < slide.zoomSteps; step += 1) {
          await viewer.getByRole('button', { name: 'Zoom in' }).evaluate(button => button.click())
        }
        await viewer.locator('.image-viewer__viewport').evaluate(element => {
          element.scrollLeft = 0
          element.scrollTop = 0
        })
        const expectedZoom = `${100 + slide.zoomSteps * 50}%`
        if (await viewer.locator('output').textContent() !== expectedZoom) {
          throw new Error(`Expected a ${expectedZoom} image zoom on slide ${slide.index}.`)
        }
      }
      if (slide.focusPans) {
        const imageViewport = viewer.locator('.image-viewer__viewport')
        for (const position of slide.focusPans) {
          await imageViewport.evaluate((element, pan) => {
            const horizontal = typeof pan.right === 'number' ? pan.right : pan.right ? 1 : 0
            const vertical = typeof pan.bottom === 'number' ? pan.bottom : pan.bottom ? 1 : 0
            element.scrollLeft = Math.round((element.scrollWidth - element.clientWidth) * horizontal)
            element.scrollTop = Math.round((element.scrollHeight - element.clientHeight) * vertical)
          }, position)
          await page.waitForTimeout(position.pause)
        }
      } else {
        await page.waitForTimeout(slide.zoomPause ?? 1600)
      }
      await viewer.locator('[data-close]').evaluate(button => button.click())
      await page.waitForFunction(() => !document.querySelector('.image-viewer')?.open)
    }
    await page.waitForTimeout(slide.pause)
    if (slide.index < slides.length - 1) {
      await page.evaluate(index => window.Reveal.slide(index), slide.index + 1)
      await page.waitForFunction(
        expected => window.Reveal.getIndices().h === expected,
        slide.index + 1,
        { timeout: 5000 },
      )
    }
  }
} finally {
  try {
    if (recordingStarted) await page.screencast.stop()
  } finally {
    await page.setViewportSize(originalViewport)
    await page.goto(url)
  }
}
return {
  path: outputPath,
  slidesRecorded: slides.length,
  zoomedSlides: slides.filter(slide => slide.zoom).map(slide => slide.heading),
  viewport: `${recordingViewport.width}x${recordingViewport.height}`,
}
