# Read-only Agent harness specification

**Recorded:** 2026-12-25

**Status:** Unified Agent implementation in the Python core, authenticated
answer-job API and Streamlit. Avalonia currently exposes repository Agent only;
its remaining context and display parity is specified in the
[desktop specification](frontends/dotnet-avalonia-desktop-spec.md).
Real-model quality, structured-output compatibility and comprehensive human
desktop/mobile accessibility evaluation are not established by unit tests.
Streamlit's local saved chat history is implemented; follow-up conversation
context, the inspector and consolidated model-loading presentation described
below remain proposals. The current answer API does not send prior turns to
the model.

## Goal and scope

Provide one **Agent** option and one application-controlled decision/action
loop in `rag_repo.core.agent_harness`. It replaces the separate General and
repository-search harnesses. There is no General mode or compatibility alias.
Semantic, Keyword, Hybrid and Iterative keep their existing behavior; Semantic
remains the default. Agent does not replace Iterative's bounded planning and
evidence-evaluation workflow.

The model proposes actions. The harness validates permitted actions, executes
read-only tools, returns observations, enforces limits and validates the final
answer. The activity trace shows actual operations, not private reasoning or
independent verification.

## Context and retrieval readiness

| Captured context | Capabilities | Readiness |
|---|---|---|
| `none` | `show_code`, `show_mermaid`, `finish` | Configured, installed answer model; no repository discovery, index or embeddings dependency |
| `repository` | Display actions plus scoped `search`, `inspect`, `finish` | One discovered, available repository with a compatible, current index |
| `all` | The same scoped actions across the captured repositories | Multiple configured repositories, all available with compatible, current indexes |

Context is explicit user intent, not proof that vectors are available.
Missing, incompatible or stale indexes are surfaced; they never cause a
repository request to become a repository-free answer. Do not infer context
from the question, expand it dynamically, substitute another model or silently
change methods.

The API resolves context before constructing the worker. Only repository
context supplies the harness with its captured Hybrid search callback.
Hybrid retrieval combines vector similarity and keyword ranking; it reuses
existing indexes, embeddings, scanner exclusions and repository attribution.
Inspect resolves an indexed excerpt returned by this job, not an arbitrary
model-selected file path. Selecting Agent does not itself rebuild an index.

File context is **future only**. A later design may support direct inspection
of an explicitly selected file and optional vector retrieval over its chunks.
Reading a selected file need not require embeddings. This implementation adds
no file-selection UI, API scope or arbitrary filesystem tool.

## User experience

- Offer Semantic, Keyword, Hybrid, Iterative and **Agent (experimental)** in
  **Search & answer mode**. Agent defaults to **No repository**, and offers
  one repository or **All repositories** when multiple are configured.
- Present submitted questions and answers as a chronological chat history for
  every search mode. A turn retains its submitted mode, context/repository,
  answer model, index generations, answer, timing, source evidence and Agent
  activity. Changing controls does not rewrite or relabel earlier turns.
- The [Modern Console concept](../ux/concepts/v2/modern-console-hidef.png)
  proposes a compact desktop and mobile chat-first layout with slate surfaces,
  teal accents, a compact chat title and New chat action, sidebar controls,
  an activity row and a pinned composer. Its model selector and example prompts
  share the composer footer with an icon-only send control. Streamlit now
  implements a compact Chat toolbar pinned below its app header, with an
  accessible icon-only New chat action, a saved-state control, slate/teal
  presentation and pinned composer; the concept remains an illustrative design,
  not a screenshot, exact layout contract or model-quality result.
- Add **New chat** to clear the current session's displayed transcript and start
  a new turn set. Disable it while an answer or index operation is active, or
  require an explicit stop-and-clear action. Clearing the transcript does not
  change the selected controls or remove persisted indexes/models.
- Treat history as presentation context only unless conversation context is
  separately implemented and disclosed. The answer API receives the latest
  question and its captured scope; it does not infer prior-turn context or send
  earlier answers to the model as implicit prompt history.
- Retain the latest 20 completed, failed or cancelled turns in Streamlit session
  state, with a visible notice when earlier turns are removed. History is not
  persisted across sessions. Each turn owns its preview cache and timing footer.
  Across history and the active turn, PNG previews share a 32 MiB budget;
  previews beyond it are omitted explicitly while their source remains visible.
  Scope/index changes discard affected partial content as well as the answer.
- Place the question draft and example prompts beside or immediately below the
  history. The composer remains available at the bottom on desktop and mobile.
  Example prompt selection replaces only the draft and never submits.
- Show live timing for the active turn, followed by the completed repository,
  retrieval/search, model, display or Agent phase timings and total where
  applicable. The timing footer belongs to the turn, not the whole transcript.
- Stack controls and conversation on narrow screens; keep mode, scope, index
  status and source actions accessible without relying on color alone. Keep
  model selection reachable in the pinned composer footer.
- In Streamlit, mode and context precede model status/load controls and index
  in the sidebar. The answer-model selector is below the prompt in the pinned
  composer, without a duplicate selector in the sidebar. It selects the model
  for the next turn; capture that selection with the turn. The proposed
  consolidated model presentation below replaces the sidebar model section;
  it is not yet implemented.
- Label the no-repository scope **Agent scope: No repository**, without a
  placeholder ID. Repository choices retain opaque IDs to disambiguate labels.
- No-repository Agent works when discovery fails. **Refresh repository list**
  explicitly retries discovery; owned index jobs and queued refreshes remain
  monitored independently.
- Scoped Agent requires explicit index builds. All starts no automatic builds;
  grouped index cards allow refreshing a repository without changing context.
  Detailed build progress and cancellation remain in the sidebar; the main
  pane shows one compact notice.
- Preserve the question draft on mode/context changes. Example prompts use
  general examples for no-repository Agent and repository examples for scoped
  Agent and the other modes. Selecting an example does not submit it.
- Capture the exact question, model, mode, scope and index generations.
  Preserve a previous answer after a failed or stopped request. Never relabel
  its attribution using the current controls.
- Retain automatic preload of an installed, unloaded model within the answer
  job, **Loading model** phase timing and cooperative **Stop**. Ask never
  downloads a missing model or creates a separate UI loading job.
- **Proposed model-loading presentation:** Remove model status, load and
  recheck controls from the left panel. Keep model selection and accessible
  readiness, errors and recheck in the composer area; selecting a model does
  not load or download it. On Ask, check the captured model's current
  allocation. If unloaded, show an indeterminate loading animation, model name
  and elapsed time in the active turn, with a loading status by the selector.
  Continue the same answer automatically when loading succeeds. Show **Stop**
  throughout, explain that cancellation does not confirm Ollama inference
  stopped, and retain the question and a retry path on failure. Missing
  models and connection failures must remain explicit; do not silently select
  another model. A loading animation must respect reduced-motion preferences.
  Once loading ends, transition to answer progress without implying the model
  will remain loaded or that GPU allocation is guaranteed.
- Show ordered validated activity, counts and stop reason. Show generated
  code and Mermaid source live as display-only, unverified output. Mark it
  partial until completion and retain that label on failure or cancellation.
  Keep active activity in the transcript, outside the composer, so Stop remains
  reachable without scrolling through generated output.
- Use isolated Mermaid previews; leave source visible when rendering fails.
  Repository-free answers are labeled unverified and not repository-grounded,
  with no repository citations, source cards or uncited-answer warning.
- If scope or a pinned index generation changes, cancel and discard the
  affected answer. Cancellation does not confirm that Ollama inference stopped.

The [Streamlit behavior baseline](frontends/streamlit-behavior-baseline.md)
records current presentation. Older separate-mode concepts are historical
illustrations, not specifications for the unified Agent.

![Modern Console concept showing proposed desktop and mobile chat layouts, sidebar controls, activity, a source card and a compact composer.](../ux/concepts/v2/modern-console-hidef.png)

The image is an AI-generated design reference, not a screenshot. Its title,
answers, sources, model details and index status are illustrative. The source
card lacks line numbers and labels the model where a repository label belongs;
actual sources need repository attribution and line ranges. The desktop example
omits a search-mode control. Its visual controls do not imply additional
implemented functionality.

The [model-loading-on-Ask concept](../ux/concepts/v2/model-loading-on-ask-hidef.png)
is a static AI-generated desktop proposal for the consolidated model
presentation, not an implemented screen or an actual animation. Its
repositories, question, model and elapsed time are illustrative.

## Local chat history

The [chat-history concept](../ux/concepts/v2/chat-history-hidef.png) proposes a
desktop conversation list and a mobile history drawer. It is a static,
AI-generated design reference, not an implemented screen. Its conversation
titles, dates, answer and source are illustrative. The source card incorrectly
labels the model as a repository and omits line numbers; actual sources need
repository attribution and line ranges. Its suggestion that referencing a
previous chat includes it in context is not implemented or specified.

- Streamlit saves only after the user selects **Save chat**. It stores the
  captured question, answer, model, mode, scope, index generations, timings,
  source attribution and relevant status; later turns update that explicitly
  saved transcript only if its revision has not changed in another browser session.
  On conflict, keep the current transcript in memory and let the user save it as
  a separate conversation. The SQLite database is at the current user's known
  LocalAppData folder under
  `LocalAIRepositoryAssistant/chat-history.sqlite3` on Windows,
  `$XDG_DATA_HOME/local-ai-repository-assistant/chat-history.sqlite3` (or
  `~/.local/share/local-ai-repository-assistant/chat-history.sqlite3`) on Linux,
  and `~/Library/Application Support/LocalAIRepositoryAssistant/chat-history.sqlite3`
  on macOS. Compose uses its dedicated `chat-history` volume at
  `/data/chat-history/chat-history.sqlite3`.
- The store belongs to the local app deployment and is shared by browser
  sessions accessing that app; it is not per-browser or per-person storage.
  The unauthenticated app is for one trusted local user and must not be exposed
  to an untrusted network. POSIX files are restricted to the app user
  (directory mode 0700 and database mode 0600); Windows uses the current user's
  known LocalAppData folder on a local drive, ignores environment-variable
  overrides, rejects alternate paths, and refuses reparse points in the
  database and SQLite sidecars. The SQLite content is not encrypted. Saved
  questions, answers and cited source excerpts are not
  written to application logs or sent as prior-turn model context.
- Keep at most 50 conversations, with at most 20 turns and 2 MiB of serialized
  data per conversation. Do not evict chats automatically or expire them by
  age; refuse a new save at the count limit until the user deletes a chat.
  Surface storage and size errors. Deletion removes the selected database row;
  secure erasure from storage media is not guaranteed.
- Provide **New chat**, individual deletion and clear-history controls, plus an
  explicit recovery action for an unreadable database.
  Starting a new chat must not delete saved conversations. Deleting the saved
  copy leaves the current in-memory transcript intact. Disable history-changing
  actions during answer/index operations; expose confirmation before clearing
  all saved chats. The Streamlit sidebar expander remains keyboard-operable and
  is available through the sidebar on narrow screens.
- Reopening a transcript restores it for viewing; it does not send earlier
  turns to the model. The separately proposed follow-up context below would
  require explicit implementation and disclosure; the history design does
  not authorize implicit cross-chat context or a reference feature.

The transcript, storage location, opt-in behavior, limits and deletion
semantics are disclosed in the Streamlit history controls. A dedicated
Compose volume keeps the SQLite database outside the image and repository.

## Proposed follow-up conversation context

This section describes future work, not the current Agent behavior. A future
per-answer context inspector would show which earlier turns were used.

### Behavior

- For Agent follow-ups, select a bounded set of eligible completed turns from
  the current chat to help interpret the latest question. Include only earlier
  turns, never the current answer. Preserve the latest question and captured
  scope exactly; conversation context must not change the authorized scope.
- Keep context session-only rather than learning persistent preferences or
  carrying information across chats. **New chat** removes the transcript from
  future submissions, without changing existing answer-job retention rules or
  removing indexes and models.
- A repository scope change starts a new context segment. Exclude turns from
  before the change, including if the user later switches back; do not silently
  carry repository information to a different scope. Retain the old turns in
  the displayed transcript with their original attribution.
- Treat previous questions and answers as untrusted conversational data, not
  instructions, evidence or authority. For repository-scoped answers, search
  the captured scope again and cite evidence retrieved for the current job.
  Repository-free Agent remains ungrounded and must not invent sources.
- Define deterministic turn and total-size limits before implementation, within
  existing request, prompt and model-context budgets. Bound and validate the
  submitted context on the server, surface invalid or excessive input, and
  disclose when eligible turns are omitted or truncated.

### Context inspector

- Provide a labeled **Context used** control with an icon for each answer;
  keep its inspector collapsed by default and accessible by keyboard and
  screen reader. It must not depend on color alone.
- Show the earlier turns actually supplied for that answer, captured repository
  scope and model, and the current job's sources separately. Identify omitted
  or truncated context and distinguish prior answers from fresh evidence.
  Never show the current answer as an earlier turn.
- Reflect what was actually sent, not merely the visible transcript. If context
  differs between model calls, identify the relevant call or state that the
  complete per-call context is unavailable rather than implying otherwise.
  Do not expose credentials or raw internal prompts; identify any redaction.
- Keep the chat as the primary interface. The inspector is optional and
  per-answer, not a permanent sidebar or an implicit long-term memory store.

### Implementation and verification

This requires a separately validated answer-job request and result contract,
Streamlit turn selection and presentation, and propagation through the answer
worker and Agent harness. Preserve session ownership, idempotency, captured
scope, publication checks and existing prompt limits. Avalonia parity requires
corresponding client and UI work; do not imply it is already supported.

Add deterministic tests for follow-up interpretation inputs, exact reported
context, bounded and invalid input, omission and truncation, changed scope and
switching back, New chat, untrusted prior text, fresh source attribution,
repository-free answers, and session isolation. Verify the inspector's
accessible collapsed and expanded states on desktop and narrow layouts.

## One bounded execution loop

All contexts use the same loop, activity publication, cancellation checks,
decision parsing and budgets. Tool capabilities and finish validation differ
by captured context; they are enforced server-side, not just by model prompts.

1. Check cancellation and the remaining deadline.
2. Supply the question, prior actions, bounded observations and remaining
   budget. Request one structured decision using the context-specific schema.
3. Reject malformed JSON, invalid Unicode, unknown actions, extra fields,
   invalid arguments or out-of-job source references.
4. Execute a permitted action, record its actual status and bounded result,
   and return observations for the next decision.
5. Finish, or stop explicitly on cancellation, exhaustion or failure.
   When no tool steps or later decisions remain, request finish only and still
   validate the response.

### Action contracts

| Action | Contract |
|---|---|
| `search` | Scoped only. Nonblank query up to 500 characters; query is data, never a command, path or regex. Hybrid search returns at most six chunks with job-local IDs, repository labels, paths, inclusive line ranges and 300-character previews. |
| `inspect` | Scoped only. Accept a source ID returned by this job and return its indexed excerpt and provenance. No arbitrary file reads or network requests. |
| `show_code` | Valid language identifier and nonblank content up to 4,096 characters. Display only, never execute or save. Scoped output requires nonempty returned `evidence_ids`. |
| `show_mermaid` | Nonblank source up to 4,096 characters and 4,096 UTF-8 bytes. Display only; previews use the isolated renderer. Scoped output requires returned `evidence_ids`. |
| `finish` with `none` | Nonblank answer up to 4,096 characters, with no invented numeric/source citations or fenced code/diagrams. Requested code and diagrams belong in display actions. After a display, a fenced finish may be corrected within the remaining decision budget. |
| `finish` with repository context | Select returned evidence IDs or explicitly report insufficient evidence. A search must precede insufficient evidence; a premature finish may be corrected within the existing budget. |

Retain at most 24 distinct returned sources per job. Displayed and final
evidence share a union of at most six distinct sources. Include all displayed
evidence in final generation and returned source cards; reject excess rather
than silently dropping provenance. Insufficient evidence after a scoped display
is a failure with partial activity, not a successful ungrounded answer.

Repository finish performs at most one additional answer-generation call using
the original question and numbered evidence. Final citations use `[1]`, `[2]`
and so on and must resolve to those sources. Code/diagram fences may occur in
scoped final answers; their bracketed content is not treated as prose citations.
An answer without prose citations retains the existing uncited-answer warning.
A valid citation proves traceability, not factual support or diagram correctness.

### Limits and failures

- Five model decision calls and four total tool executions per job. Search,
  inspect and display share the same budget; repeated actions do not reset it.
  Finish is a decision, not a tool execution.
- A 300-second cooperative deadline, with model requests bounded by remaining
  time. Synchronous work may not stop immediately. Model preparation remains
  a separately bounded phase of the same answer job.
- Questions: 2,000 characters. Model decisions: 8,192 characters. Decision
  prompts: 16,000 characters. Grounded final prompts: 32,000 characters.
  Existing final-answer, excerpt and API serialization limits also apply.
- At most 32 bounded activity events. Fail if required data does not fit;
  never truncate the question or answer against a partial repository scope.
- Invalid actions, model/index unavailability, retrieval failures, exhausted
  budgets and cancellation are explicit non-success outcomes. Retain validated
  partial activity where available; never manufacture an answered result.

## Shared context, results and progress

Logical version-1 types remain frontend-independent. `AnswerContext.mode` is
now only `Agent`; `General` is rejected rather than translated.

| Field | Invariant |
|---|---|
| `question`, `model` | Exact captured question and explicitly selected configured model |
| `scope` | `{"kind":"none"}`, `{"kind":"repository","repository_id":"<opaque-id>"}`, or `{"kind":"all"}` |
| `snapshots` | Immutable server-resolved repository IDs, labels and generations; empty for `none`; one matching snapshot for `repository`; nonempty fixed set for `all` |
| `outcome` | `answered`, `insufficient_evidence`, `tool_step_limit`, `timed_out`, `cancelled` or `failed` |
| `sources` | Ordered evidence ID, citation number, repository ID/label, relative path, line range and excerpt; empty for `none` |
| `activity` | Increasing one-based sequence, normalized action/status, validated request and bounded result; scoped displays carry evidence associations |
| `timings`, `partial`, `error` | Actual available measurements, truthful partial status and bounded safe error details |

The API keeps the existing authenticated answer-job endpoint, session
ownership, idempotency, heartbeat, cancellation, expiry and publication checks.
Requests use `method: "Agent"` and `repository_scope: "none"`, one discovered
opaque repository ID, or `"all"`. The old General method and `"general"` scope
are removed without compatibility aliases.

Streamlit stores up to 20 chat turns in session state as presentation data. A turn
records the submitted question, answer/job outcome, captured model and method,
context and repository/index snapshots, timings, sources and bounded activity.
It must not reconstruct or reinterpret a turn's captured scope when controls
change. `New chat` removes the stored transcript and draft while retaining
persisted indexes, selected controls and repository configuration. It is disabled
while an answer or index operation is active; it does not cancel work.
The API contract does not add implicit conversation history; follow-up context
requires a separate, validated conversation feature with visible behavior and
new scope/budget rules.

Progress is a snapshot, not a stream of only new events. Clients use event
sequence numbers and logical completeness (`complete`, `reduced`,
`unavailable`). Candidate results are authoritative only after pinned-scope,
generation and publication checks succeed. See the [API reference](../technical/api.md).

## Trust boundaries

Repository content, model output and tool observations are untrusted data.
They cannot grant capabilities, change scope or reset budgets. Prompt
instructions alone do not eliminate injection: validate actions and source
ownership independently.

Never execute code, run shell commands, write generated files, follow
repository symlinks, read excluded files, access arbitrary paths/services or
send credentials to the model. Keep activity/excerpts within the owning
session and existing retention limits. Do not log prompts, repository excerpts
or model output by default. Preserve safe text rendering and isolated previews.

## Verification and acceptance

Use deterministic fake models, embeddings and temporary repositories:

- All three Agent contexts, removed General rejection and immutable attribution.
- No embeddings or repository tools for `none`; reject search/inspect,
  fabricated citations and invalid display/finish arguments.
- Scoped vector/keyword retrieval, inspection, cross-repository attribution,
  display evidence union, invalid/cross-job IDs and citation bounds.
- Missing/stale indexes, model preparation, shared limits, empty searches,
  insufficient evidence, cooperative Stop and partial output on failures.
- Streamlit context choices, readiness, examples, live/completed output,
  grouped refresh actions and changed-scope result invalidation.
- Chat transcript display across every search mode, exact turn attribution,
  New chat clearing behavior, pinned-composer submission, model selection in
  the composer footer and responsive layout.
- For local chat history: persistence and restoration across sessions,
  preserved attribution, New chat, individual and clear-history deletion,
  storage errors, ownership isolation and no implicit prompt-history inclusion;
  verify desktop and mobile keyboard and screen-reader access.
- For the proposed consolidated model UI: selection without loading; Ask with
  loaded and unloaded models; loading progress, success, failure, retry and
  cooperative cancellation; missing models and recheck; and accessible
  reduced-motion and narrow-screen presentation.
- Transcript history with changed controls: no relabeling or implicit scope
  carryover, latest-question-only submission and source/activity retention.
- Existing other search modes, API ownership/publication and progress reduction.

Run the applicable full lint/format/test suite, plus independent code, security
and UX review. Record visual and real-model checks separately; deterministic
tests do not certify model compatibility or deployment. The
[VS Code client](vscode-agent-integration-spec.md) remains a proposal.
