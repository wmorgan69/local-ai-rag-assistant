# Read-only agent harness specification

**Status:** Proposed; not implemented or validated.

**Recorded:** 2026-12-22

## Goal

Demonstrate how a local model and an application-controlled harness can work
together as a read-only repository question-answering agent. The model proposes
actions; the harness supplies instructions and tools, validates and executes
permitted actions, returns their results, and enforces limits. Make that
interaction visible without presenting model-generated explanations as private
reasoning or verified facts.

The existing [Iterative search](search-modes-spec.md) already uses bounded
model-guided planning and evidence evaluation. The proposed mode differs by
letting the model choose the next action from a small explicit tool set and by
showing the actual tool activity. It is not a replacement for Iterative and is
not a general-purpose coding agent.

## User experience

- Rename **Search method** to **Search & answer mode** and add **Agent
  (experimental)** alongside Semantic, Keyword, Hybrid and Iterative.
  Semantic remains the default; preserve existing modes and their behavior.
- Explain in the selector help that Agent chooses read-only search actions
  within a limited harness, while Iterative uses its existing bounded
  search-and-refine workflow. Agent uses Hybrid search internally; it does not
  add a second search selector.
- Keep the existing question, repository scope, answer-model selection, index
  readiness, source cards, timings, warnings and cooperative **Stop** action.
  Capture the question, selected model, mode and scope at submission and show
  them with the resulting answer, even if the controls subsequently change.
- In the answer area, show a live **Agent activity** timeline and retain it
  with the completed result. Each event shows its actual action and status;
  expandable details show the validated tool request and bounded result,
  including source identifiers and locations where applicable. Show empty
  results and errors rather than implying success. For example:

  1. Search for `configuration loading` — sources found.
  2. Inspect a returned source — excerpt and line references.
  3. Search for `startup configuration usage` — sources found.
  4. Finish — answer with citations, or insufficient evidence.

  These terms and outcomes are illustrative, not claims about a repository.
  Status labels are generated from harness events, not invented summaries of
  model thought. Do not expose hidden chain-of-thought or claim that activity
  is the model's internal reasoning. Display model-supplied text as untrusted
  text, not as verified reasoning.
- Show an explicit terminal reason: answered, insufficient evidence, tool-step
  limit reached, timed out, cancelled or failed. A limit, cancellation or error
  is not a successful answer. Preserve a previous answer when a subsequent
  attempt fails, as in the
  [Streamlit behavior baseline](frontends/streamlit-behavior-baseline.md).
  Make the timeline usable with a keyboard and at desktop and mobile widths.

### UI prototype

These wireframes illustrate the proposal, not implemented screens. The
repository, model, answer, paths and source excerpts below are fictional.
They show the intended hierarchy rather than exact styling.

**Sidebar: mode selector open**

```text
  Search & answer mode  (?)
  +---------------------------------+
  | Agent (experimental)          v |
  +---------------------------------+
  | Semantic                        |
  | Keyword                         |
  | Hybrid                          |
  | Iterative                       |
  | Agent (experimental)       [x]  |
  +---------------------------------+
  Agent chooses read-only search
  actions within a limited harness.
```

**Answer area: while running**

```text
  Question
  +--------------------------------------------------------+
  | Where is configuration loaded?                         |
  +--------------------------------------------------------+
  [Stop]
  Stopping may take time; inference may continue.

  Agent activity                                  Running
  Model: local-model  |  Mode: Agent  |  Scope: example
  Elapsed: 12s  |  Tool steps: 2 of 4

  v 1. Search: configuration loading          2 results
      Request: configuration loading
      Results: [S1] config.py:10-12, [S2] app.py:20-22
  > 2. Inspect [S1]                           Complete
  . Waiting for next model decision
```

Expanded details show the actual validated request and bounded result; the
example abbreviates them. Events can be expanded or collapsed. Status and
counts come from the harness, not a reconstruction of model reasoning.

**Answer area: completed**

```text
  Answer                                          Answered
  Model: local-model  |  Mode: Agent  |  Scope: example
  Question: Where is configuration loaded?

  Configuration is loaded during startup. [S1]

  Agent activity                                  Complete
  Tool steps: 2 of 4  |  Stop reason: answered
  > 1. Search: configuration loading           2 results
  > 2. Inspect [S1]                           Complete
    3. Finish                                 Answered

  Sources
  v [S1] example / config.py:10-12
      "Configuration is loaded during startup."

  Retrieval: ...  |  Model: ...  |  Total: ...
```

The source and answer are illustrative, not verified evidence. A citation
does not prove support. On narrow screens, stack metadata, wrap long queries
and paths, and keep the activity controls and source excerpts readable
without horizontal scrolling. For a failed, cancelled or limited run, replace
the answered state with the actual outcome and label its trace incomplete;
do not display a fabricated answer.

## Proposed harness

The Streamlit frontend continues to use the authenticated private API; the
harness runs server-side using the selected local Ollama model and existing
retrieval core. The MCP adapter remains a separate read-only integration and
is not required for this mode.

1. Capture the user's question, selected model and scope, and establish the
   same current index snapshot and freshness requirements used by existing
   answer jobs.
2. Ask the model for one structured decision: search, inspect a previously
   returned source, or finish. The harness validates the action and arguments
   before executing it; the model cannot directly execute a tool.
3. Return a bounded tool result to the model and record a matching activity
   event. Repeat until the model finishes or a limit, cancellation or error
   stops the job.
4. If the model finishes with usable evidence, generate a grounded answer from
   the original question and selected retrieved excerpts. If there is no
   usable evidence, report insufficient evidence rather than producing a
   repository-specific answer from model memory.

The harness owns the stop decision and budgets; a model request to continue
cannot override them. Use a structured decision contract with explicit
validation. An unsupported model, malformed decision, unknown action or invalid
argument is an explicit failure, not a silent fallback to another mode or
model. Verify structured-output support with actual configured models before
claiming compatibility; no specific model is guaranteed to work.

### Tools and evidence

| Action | Contract |
|---|---|
| Search | Accept a bounded text query and search the captured scope with existing Hybrid retrieval. Return up to six indexed chunks with source identifiers, repository labels, paths and line ranges. The query is data, never a command, filesystem path or regex. |
| Inspect source | Accept only a source identifier returned earlier in this job. Return the associated indexed excerpt and provenance; do not open a model-selected path or fetch additional arbitrary file content. |
| Finish | Request completion with selected source identifiers already returned by this job, or report insufficient evidence. Finish is a decision, not a filesystem or execution tool. |

Retain at most six distinct selected chunks for final answer generation. Source
identifiers must be bound to the captured scope and index snapshot. The final
answer and source cards must refer only to excerpts actually supplied for
generation; reject invalid source references and retain the existing
uncited-answer warning where applicable. A valid citation or matching excerpt
does not establish that the answer is relevant or supported: users must inspect
the evidence.

Reuse the existing index, scanner exclusions and multi-repository behavior,
including the requirement that every selected repository be available and
current for **All repositories**. Do not read excluded files or follow
repository symlinks. No index rebuild should be required solely to select
Agent mode.

### Limits and failure handling

Initial implementation targets, to be verified against local models and
hardware:

- At most four tool executions in total and five model decision calls, plus
  at most one final answer-generation call. An inspect counts as a tool
  execution. Repeated searches count even if they return the same evidence.
- A 300-second cooperative deadline for the whole agent job, with each model
  request bounded by the remaining time. Cancellation and deadlines are
  checked between operations; an in-flight synchronous operation may not
  stop immediately, and Ollama does not confirm inference has stopped.
- Bound query, excerpt, model-output, event and total prompt sizes before
  execution and serialization; retain the existing 2,000-character question
  limit. Fail explicitly if required data cannot fit. Never silently truncate
  the question or use a partial repository scope.
- If the step limit or deadline is reached before a valid finish, report that
  outcome without manufacturing a final answer. Preserve completed activity
  as partial trace when available, clearly labeled as incomplete. Surface
  unavailable indexes or models, invalid outputs, retrieval failures and
  cancellation; do not silently retry with another method, scope or model.

Exact byte and token caps should be chosen and documented during
implementation, with tests proving that the API's existing response and job
limits are respected. These proposed budgets are safeguards, not guarantees of
answer quality or exact elapsed time.

## API, progress and trust boundaries

- Extend the existing session-owned answer job and polling contract to accept
  the new mode and return ordered, bounded activity events while running and
  in the terminal result. Polling must not duplicate events or lose earlier
  events on rerun; define stable event order and bounded snapshot or cursor
  semantics in the API contract before implementation. Preserve current
  idempotency, heartbeat, job expiry, cancellation and authorization behavior.
  Expose partial activity for failed and cancelled jobs without turning those
  terminal states into success.
- Keep activity and source content within the owning session and existing
  retention limits; do not introduce persistent trace history or cross-session
  access. Do not log prompts, excerpts, credentials or model output by default.
  Visible activity may contain repository text, so apply the existing safe
  rendering and source privacy rules.
- Repository content, tool results and model output are untrusted. A retrieved
  instruction cannot grant tools, alter scope or change harness limits.
  Prompt instructions alone do not eliminate prompt injection; validate all
  actions and references independently. Do not execute repository content,
  run shell commands, write files, access arbitrary paths or network services,
  or pass credentials to the model.
- Existing clients and modes must remain compatible. Update the API contract
  and frontend baseline when implemented; a non-Streamlit frontend must not
  advertise the mode until it supports the new contract and activity display.

## Verification and acceptance

- Deterministic fake-model tests cover search, inspect, multiple decisions,
  valid finish, no evidence, empty searches and a supported answer using only
  returned excerpts. Verify source IDs, line references, scope and snapshot
  isolation, including All repositories and missing or stale indexes.
- Test unknown tools, malformed structured output, invalid or cross-job source
  IDs, oversized inputs and outputs, prompt-injection attempts, step and time
  limits, unavailable models, search failures and cooperative cancellation.
  Verify that none invoke unapproved actions or silently change modes.
- API and Streamlit tests cover ordered live progress, polling without
  duplicates, session isolation, expiry, partial failure traces, cancellation,
  attribution, previous-answer preservation and accessible narrow layouts.
  Verify existing modes, defaults and clients remain unchanged.
- Compare Iterative and Agent with the same repository revision, indexed
  scope, model and questions, including a multi-file question and an
  unanswerable question. Record tool/model calls, elapsed time, stop reason,
  sources and human-checked support. Report errors and latency as well as
  successes; do not publish sensitive excerpts. A prompt-only comparison is
  optional and is not required as an application mode.
- Run a real local-model and desktop/mobile UI evaluation before claiming the
  experience works in practice. Document unsupported models, unverified
  configurations and measured limitations; deterministic tests alone do not
  establish answer quality or resistance to prompt injection.

## Out of scope

Repository edits, arbitrary filesystem browsing, shell or code execution,
remote search, automatic model downloads or fallback, persistent agent memory,
multi-agent orchestration, MCP client integration and claims of autonomous
correctness are not part of this proposal.
