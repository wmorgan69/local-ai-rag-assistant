---
name: video-review
description: Prepare timestamped local video frames for an independent read-only UX review.
---

# Video review

The parent agent prepares the evidence; the `ux-reviewer` remains read-only.
Treat videos and frames as potentially sensitive. Do not upload them to
external services or commit temporary evidence.

1. Confirm that local `ffmpeg` is available and the input file exists. If it is
   unavailable or cannot decode the video, report the limitation; do not claim
   the review was completed.
2. Choose timestamps covering the relevant states and transitions. Extract
   frames into a new, uniquely named temporary directory; use the actual
   approved input path and timestamps instead of the examples below:

   ```powershell
   $video = (Resolve-Path -LiteralPath 'C:\path\to\approved-demo.webm' -ErrorAction Stop).Path
   $frames = Join-Path ([System.IO.Path]::GetTempPath()) ('rag-video-review-' + [guid]::NewGuid().ToString('N'))
   New-Item -ItemType Directory -Path $frames -ErrorAction Stop | Out-Null
   foreach ($seconds in @(1, 5, 10)) {
       $frame = Join-Path $frames ('frame-{0:D6}s.png' -f $seconds)
       & ffmpeg -hide_banner -loglevel error -nostdin -n -ss $seconds -i $video -frames:v 1 $frame
       if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $frame -PathType Leaf)) {
           throw "Frame extraction failed at ${seconds}s; check the input and timestamp."
       }
       Write-Output ("Requested {0}s: {1}" -f $seconds, $frame)
   }
   ```

3. Inspect the extracted images before passing their absolute paths, requested
   timestamps, video context and specific questions to the reviewer. Ask the
   reviewer to state whether the frames could actually be read.
4. Report sampling limitations: requested timestamps are approximate, still
   frames do not establish continuous motion or audio, and video does not
   replace live keyboard, accessibility or responsive checks.
5. After review and follow-up, remove only the temporary files and directory
   created for this review. Do not delete the source video or shared folders.
