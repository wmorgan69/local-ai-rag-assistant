// The caller must provide a new path in a private temporary directory and
// publish the result without overwriting existing files.
async function recordVscodeWindowShare(page, videoPath, recordingDurationMs = 30000, chapterTitle = 'MCP search: What UI frameworks are used?') {
  if (!videoPath || videoPath.includes('/path/to/session-storage/')) {
    throw new Error('Set videoPath to a writable session-storage path before recording.');
  }
  if (!Number.isInteger(recordingDurationMs) || recordingDurationMs < 1000 || recordingDurationMs > 180000) {
    throw new Error('Recording duration must be between 1 and 180 seconds in whole milliseconds.');
  }
  if (await page.evaluate(() => document.visibilityState) !== 'visible') {
    throw new Error('The share preview page must be visible.');
  }
  if (!await page.locator('#content-reviewed').isChecked()) {
    throw new Error('Inspect the shared window and confirm the approved, non-sensitive content first.');
  }

  const share = await page.locator('#window-preview').evaluate(video => {
    const stream = video.srcObject;
    const track = stream?.getVideoTracks()[0];
    return {
      active: stream?.active === true,
      readyState: video.readyState,
      width: video.videoWidth,
      height: video.videoHeight,
      trackState: track?.readyState,
      trackId: track?.id,
      displaySurface: track?.getSettings().displaySurface ?? null,
    };
  });
  if (
    !share.active
    || share.readyState < 2
    || share.width < 1
    || share.height < 1
    || share.trackState !== 'live'
    || share.displaySurface !== 'window'
  ) {
    throw new Error('A live window-surface preview is required; no recording was started.');
  }

  const viewport = await page.evaluate(() => ({ width: innerWidth, height: innerHeight }));
  const even = value => Math.max(2, Math.floor(value / 2) * 2);
  const scale = Math.min(1, 1280 / viewport.width);
  await page.evaluate(() => {
    const video = document.querySelector('#window-preview');
    video.captureVisibilityChanged = document.visibilityState !== 'visible';
    video.captureVisibilityListener = () => {
      if (document.visibilityState !== 'visible') video.captureVisibilityChanged = true;
    };
    document.addEventListener('visibilitychange', video.captureVisibilityListener);
  });
  let failure;
  try {
    await page.screencast.start({
      path: videoPath,
      size: { width: even(viewport.width * scale), height: even(viewport.height * scale) },
    });
    let captureFailure;
    try {
      await page.screencast.showActions();
      await page.screencast.showChapter(chapterTitle);
      const interrupted = await page.evaluate(({ trackId, duration }) => new Promise(resolve => {
        const interval = setInterval(() => {
          const video = document.querySelector('#window-preview');
          const stream = video.srcObject;
          const track = stream?.getVideoTracks()[0];
          if (
            video.captureVisibilityChanged
            || document.visibilityState !== 'visible'
            || stream?.active !== true
            || track?.readyState !== 'live'
            || track.id !== trackId
          ) {
            clearInterval(interval);
            clearTimeout(timeout);
            resolve(true);
          }
        }, 250);
        const timeout = setTimeout(() => {
          clearInterval(interval);
          resolve(false);
        }, duration);
      }), { trackId: share.trackId, duration: recordingDurationMs });
      if (interrupted) {
        throw new Error('The preview stopped or became hidden during recording; inspect the partial video.');
      }
      const stillSharing = await page.locator('#window-preview').evaluate((video, trackId) => {
        const stream = video.srcObject;
        const track = stream?.getVideoTracks()[0];
        return !video.captureVisibilityChanged
          && stream?.active === true && track?.readyState === 'live' && track.id === trackId;
      }, share.trackId);
      if (!stillSharing || await page.evaluate(() => document.visibilityState) !== 'visible') {
        throw new Error('The preview stopped or became hidden during recording; inspect the partial video.');
      }
    } catch (error) {
      captureFailure = error;
    } finally {
      try {
        await page.screencast.stop();
      } catch (error) {
        if (captureFailure) {
          throw new AggregateError([captureFailure, error], 'Recording and screencast stop both failed.');
        }
        throw error;
      }
    }
    if (captureFailure) throw captureFailure;
  } catch (error) {
    failure = error;
  } finally {
    try {
      const becameHidden = await page.evaluate(() => {
        const video = document.querySelector('#window-preview');
        const hidden = video.captureVisibilityChanged;
        document.removeEventListener('visibilitychange', video.captureVisibilityListener);
        delete video.captureVisibilityListener;
        delete video.captureVisibilityChanged;
        return hidden;
      });
      if (becameHidden && !failure) {
        failure = new Error('The preview stopped or became hidden during recording; inspect the partial video.');
      }
    } catch (error) {
      if (failure) {
        failure = new AggregateError([failure, error], 'Recording and visibility cleanup both failed.');
      } else {
        failure = error;
      }
    }
  }
  if (failure) throw failure;
  return { videoPath, recordingDurationMs, viewport, share };
}

if (typeof module !== 'undefined') {
  module.exports = recordVscodeWindowShare;
}
