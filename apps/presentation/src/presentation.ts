declare const RevealMarkdown: unknown
declare const Reveal: {
  initialize(options: { hash: boolean; plugins: unknown[] }): Promise<void>
}

void Reveal.initialize({ hash: true, plugins: [RevealMarkdown] }).then(() => {
  const viewer = document.querySelector<HTMLDialogElement>('.image-viewer')!
  const viewport = viewer.querySelector<HTMLElement>('.image-viewer__viewport')!
  const image = viewer.querySelector<HTMLImageElement>('img')!
  const error = viewer.querySelector<HTMLElement>('.image-viewer__error')!
  const zoomIn = viewer.querySelector<HTMLButtonElement>('[data-zoom-in]')!
  const zoomOut = viewer.querySelector<HTMLButtonElement>('[data-zoom-out]')!
  const output = viewer.querySelector<HTMLOutputElement>('output')!
  let zoom = 1

  function renderZoom(): void {
    const fitWidth = Math.min(
      viewport.clientWidth,
      viewport.clientHeight * image.naturalWidth / image.naturalHeight,
    )
    image.style.width = `${fitWidth * zoom}px`
    output.textContent = `${Math.round(zoom * 100)}%`
    zoomOut.disabled = zoom <= 1
    zoomIn.disabled = zoom >= 4
  }

  document.querySelectorAll<HTMLImageElement>('.reveal .slides section img').forEach((slideImage) => {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'slide-image'
    button.setAttribute('aria-label', `Zoom image: ${slideImage.alt}`)
    slideImage.replaceWith(button)
    button.append(slideImage)
    const hint = document.createElement('span')
    hint.textContent = 'Select image to zoom'
    button.append(hint)
    button.addEventListener('click', () => {
      error.hidden = true
      image.alt = slideImage.alt
      image.src = slideImage.src
      zoom = 1
      viewer.showModal()
      if (image.complete && image.naturalWidth) renderZoom()
    })
  })

  image.addEventListener('load', () => { error.hidden = true; renderZoom() })
  image.addEventListener('error', () => {
    error.hidden = false
    zoomIn.disabled = true
    zoomOut.disabled = true
  })
  zoomIn.addEventListener('click', () => { zoom = Math.min(4, zoom + 0.5); renderZoom() })
  zoomOut.addEventListener('click', () => { zoom = Math.max(1, zoom - 0.5); renderZoom() })
  viewer.querySelector<HTMLButtonElement>('[data-close]')!.addEventListener('click', () => viewer.close())
  window.addEventListener('resize', () => { if (viewer.open && image.naturalWidth) renderZoom() })
  document.addEventListener('keydown', (event) => {
    if (viewer.open) event.stopPropagation()
  }, true)
})
