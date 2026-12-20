# .NET Avalonia desktop UX specification

**Status:** Proposed, not implemented or visually validated. This is a
native Linux Avalonia desktop displayed remotely through noVNC, not a web
redesign of Streamlit. See the [implementation specification](../../../plans/frontends/dotnet-avalonia-desktop-spec.md)
and [shared visual concepts](../../README.md). Concept images are illustrative,
not screenshots or verified answers.

## Layout

Use the shared dark, high-contrast visual language and recognizable repository,
model, index, answer and source groupings. Preserve semantic behavior rather
than copying the concept images literally. The desktop window must resize
without clipping essential controls or obscuring error and cancellation states.

Wide window:

```text
+-----------------------------------------------------------------------+
| Repository Assistant                             Local / connection   |
+---------------------------+-------------------------------------------+
| Repository                | Ask your repository                       |
| [scope selector        v] | Answers grounded in your source code       |
| Index status / skips      | [Question                          ] [Ask] |
|                           |                                           |
| Model                     | Answer                       [Clear answer] |
| [model selector        v] | model / method / repository scope          |
| [Load model]              | Original question                         |
| allocation / [Recheck]    | Answer text / warnings                    |
|                           | Timings and search details                |
| Search method             |                                           |
| [method selector       v] | Sources: repository / path / line range   |
| method help               | [Expand excerpt and diagram preview]      |
|                           |                                           |
| Index                     |                                           |
| freshness / progress      |                                           |
| [Build / refresh index]   |                                           |
+---------------------------+-------------------------------------------+
```

In a narrow window, stack the repository/model/search/index controls above the
question and answer in a scrollable layout; stack question and Ask, and show a
label for the load action. Keep all controls reachable by keyboard. A narrow
browser viewport may scale or scroll the remote desktop: verify actual noVNC
resize/scaling behavior rather than claiming native mobile support.

## Controls and states

| Area | Required behavior |
|---|---|
| Connection | Identify the app and show local API connection failures with a recovery action. Do not imply that browser connection means model or index readiness. |
| Repository | List configured labels, availability and index state. Disable the selector for one repository; offer **All repositories** only for multiple repositories. Report missing, unavailable, stale and skipped-file states and show skipped-file details. |
| Index | For an available individual scope, automatically attempt a missing build; offer **Build / refresh index** when permitted. Show phase, progress, queued and active builds, including an owning session's cancellation even after switching scope. All cannot build; direct users to select each repository. Disable Ask during a queued or active build and show busy/failure/cancel states. |
| Model | List configured models with installed/unavailable status. Show last-observed allocation or unknown/not loaded. Offer **Load model**, cancellation and **Recheck model**, with progress and errors. Loading may unload another model, never downloads one and does not guarantee GPU allocation. |
| Search | Offer Semantic (default), Keyword, Hybrid and Iterative with concise trade-offs. Keep selection during the desktop session; explain Iterative's bounded planning and evidence evaluation, not a guarantee of correctness. |
| Question | Multiline input, maximum 2,000 characters. Enable Ask only for a nonblank question and valid ready scope/model with no blocking operation. Show why it is unavailable. During an answer, disable input, replace Ask with **Stop**, and show phase, live elapsed time and iterative progress when reported. |
| Answer | Display captured model, method and scope, original question, answer and phase/total timings. Warn visibly when uncited or earlier than the current scope/index. **Clear answer** removes displayed answer state. Preserve a previous answer when a later attempt fails and label that failure; provide error dismissal where appropriate. |
| Sources | Show each source ID, repository label, relative path and line range, with expandable original excerpt. Show Iterative search targets versus answer requirements, cited/not-cited selections and checked literal quotations; flag potentially incomplete lines and do not equate matches with support. Preview only complete Mermaid fences from retrieved source, locally and safely; retain source text and explain unavailable previews. |

During first indexing, replace the question area with the current phase and
progress or a waiting/error state. The question form returns when ready. Model
and index actions reflect existing operation conflicts; a refresh requested
while the session's answer is running waits for that answer. Cancellation is
cooperative and can take time; explicitly state that Ollama does not confirm
when inference stops. A reconnecting browser returns to the same shared desktop,
not a new private session.

## Accessibility and interaction

- Use readable typography, visible focus, labeled controls, logical tab order,
  keyboard-operable selectors/expanders/actions and text in addition to status
  colors or icons. Maintain contrast in normal, disabled and warning states.
- Keep long paths, quotations and error messages selectable and readable;
  wrap or scroll without hiding line ranges or destructive controls. Announce
  progress and errors through the accessibility facilities Avalonia and the
  remote-display path actually support; verify rather than assuming browser
  screen readers can inspect the native UI through a VNC canvas.
- Show actionable errors for API/session expiry, missing model, unavailable
  repository, stale index, capacity contention, cancellation and expired
  results. Never present an old answer as the result of a failed new request.
  Do not expose credentials or source content in diagnostic messages.

## UX acceptance

Use deterministic fixture data to inspect initial setup, no repositories,
missing/stale index, queued/building/cancelled index, missing/loading model,
answer progress/stop, successful and uncited answers, source expansion,
Iterative details, Mermaid success/failure, earlier-answer and API failure
states. Verify wide and narrow noVNC viewports, keyboard navigation, scaling,
reconnection and long source paths. Capture only synthetic content and record
the viewport, browser, host and limitations. A visual mockup is not evidence
that these interactions work.
