# .NET Avalonia desktop UX specification

**Status:** Deployed locally with Podman; visual review is complete for the
user-reviewed scope. Screen-reader and real-use narrow-window accessibility
remain unverified.
This is a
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
| Repository Assistant                      Local / connection      [...] |
+---------------------------+-------------------------------------------+
| Repository                | Ask your repository                       |
| [scope selector        v] | Answers grounded in your source code       |
| Readiness / skip badges   | [Question                          ] [Ask] |
|                           |                                           |
| Model                     | Answer                       [Clear answer] |
| [model selector v] [Load] | model / method / repository scope          |
|                           | Original question                         |
| allocation / [Recheck]    | Answer text / warnings                    |
|                           | Timings and search details                |
| Search method             |                                           |
| [method selector       v] | Sources: repository / path / line range   |
| [Search method guidance]  | [Expand excerpt and diagram preview]      |
|                           |                                           |
| Index                     |                                           |
| freshness / progress      |                                           |
| [Skipped-file warnings]   |                                           |
| latest refresh summary    |                                           |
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
| Connection | Identify the app and show local API connection failures with a recovery action. The application menu provides API retry, connection details, help and about; retain the shared-desktop warning in the header. Do not imply that browser connection means model or index readiness. |
| Repository | List configured labels, availability and index state. Disable the selector for one repository; offer **All repositories** only for multiple repositories. Report missing, unavailable, stale and skipped-file states and show skipped-file details. |
| Index | For an available individual scope, automatically attempt a missing build; offer **Build / refresh index** when permitted. Show phase, progress, queued and active builds, including an owning session's cancellation even after switching scope. All cannot build; direct users to select each repository. Disable Ask during a queued or active build and show busy/failure/cancel states. |
| Model | List configured models with installed/unavailable status. Show last-observed allocation or unknown/not loaded. Offer **Load model**, cancellation and **Recheck model**, with progress and errors. Loading may unload another model, never downloads one and does not guarantee GPU allocation. |
| Search | Offer Semantic (default), Keyword, Hybrid, Iterative and experimental Agent with concise trade-offs. Keep selection during the desktop session; explain Iterative's bounded planning and evidence evaluation, and that Agent chooses read-only search actions within five model decisions and four tool steps. Neither is a guarantee of correctness. |
| Question | Multiline input, maximum 2,000 characters. Enable Ask only for a nonblank question and valid ready scope/model with no blocking operation. Show why it is unavailable. During an answer, disable input, replace Ask with **Stop**, and show phase, live elapsed time and iterative or Agent progress when reported. Agent progress shows decision/tool budgets and the action trace. |
| Answer | Display captured model, method and scope, original question, answer and phase/total timings. Warn visibly when uncited or earlier than the current scope/index. **Clear answer** removes displayed answer state. Preserve a previous answer when a later attempt fails and label that failure; provide error dismissal where appropriate. |
| Sources | Show each source ID, repository label, relative path and line range, with expandable original excerpt. Show Iterative search targets versus answer requirements, cited/not-cited selections and checked literal quotations; show Agent action requests, results and stop reason, but omit inspected source text from the trace and show an incomplete-trace notice after failure. Activity fields are limited to 4,096 characters with a visible truncation marker. Flag potentially incomplete lines and do not equate matches with support. Mark collapsed sources containing Mermaid diagrams, including when the preview limit is reached; show previews inside their source. Preview only complete Mermaid fences from retrieved source, locally and safely; retain source text, explain unavailable previews and offer retry for failed previews. |

During first indexing, replace the question area with the current phase and
progress or a waiting/error state. The question form returns when ready. Model
and index actions reflect existing operation conflicts; a refresh requested
while the session's answer is running waits for that answer. Cancellation is
cooperative and can take time; explicitly state that Ollama does not confirm
when inference stops. A reconnecting browser returns to the same shared desktop,
not a new private session.

The current desktop shows a first-index status panel instead of an empty
question form. A job submitted by this session retains its repository label,
phase and available progress when the selection changes; cancellation is
offered only while that job is known and active. The global activity endpoint
reports no owner or target, so the waiting message does not attribute that work
to a particular session or repository. A failed cancellation remains visible
and can be retried. Previous answers remain visible during indexing.
The header identifies the shared desktop and offers retry as an API action in
the application menu. Repository readiness and skipped-file badges are separate
from the compact selector; skipped details expand into a bounded scroll area in
Index. Index also shows available timestamps and comparison counts; a full
build reports that comparison counts are unavailable. The model
load action has a visible label beside the selector, and search guidance is
expandable.
If an operation's outcome is unknown, the client does not retry it or claim
that reconnect can recover it; users must check the operation and its effects
before restarting the desktop. Global index activity is only a last-observed
flag, not proof of a particular job's outcome. Other operation uncertainty is
shown separately from Index, and an active answer's Stop control remains
available when changing repositories.
An isolated synthetic noVNC session and native 1180-by-760 and 620-by-700
windows have been inspected. This was not a comprehensive visual or
accessibility audit. The user also reports running the desktop, loading/building
the model, and comparing real-model queries with Streamlit. The user reports
that cancellation during an answer and reconnect both worked as expected.
Using noVNC, the user reports Tab and Shift+Tab, visible focus, dropdowns,
expanders, Ask/Stop and errors worked with the keyboard without a mouse. The
user could not test a narrow screen. This is user-reported manual evidence;
further environment and scenario details were not specified.
It is not a formal accessibility audit. Browser scaling, broader keyboard
coverage and screen-reader access need further verification. An isolated follow-up traced a reproduced Ctrl+A
failure to Playwright's uppercase key synthesis through noVNC; native X11
Ctrl+A and Playwright `Control+a` worked. Physical-keyboard behavior remains
unverified.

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
Iterative details, Agent action traces and failure, Mermaid success/failure, earlier-answer and API failure
states. Verify wide and narrow noVNC viewports, keyboard navigation, scaling,
reconnection and long source paths. Capture only synthetic content and record
the viewport, browser, host and limitations. A visual mockup is not evidence
that these interactions work.
