# How the context-driven Agent works

There is one **Agent** mode, with one bounded loop in
[`agent_harness.py`](../../packages/python/src/rag_repo/core/agent_harness.py).
The separate General and repository-search harnesses have been replaced;
General is not an API alias. Agent remains distinct from
[Iterative search](iterative-search.md).

The model proposes structured actions. The application controls capabilities,
executes validated tools, returns observations and decides whether an answer
can be published. Generated code and diagrams are display-only: they are never
executed or saved.

## Context is not retrieval readiness

| Selected context | Available actions | Retrieval requirement |
|---|---|---|
| No repository | `show_code`, `show_mermaid`, `finish` | None; no embeddings or repository tools |
| One repository | The above plus `search` and `inspect` | That repository's available, compatible, current index |
| All repositories | The same scoped actions | Current indexes for the complete captured set |

Selecting a repository does not create vectors or prove its index is ready.
The API rejects missing, stale, incompatible or unavailable scope before
running a repository answer. It never substitutes an ungrounded answer.
File context is future work: direct selected-file inspection need not require
vectors, while chunk retrieval may be useful for larger files.

## Request and orchestration

Streamlit submits the exact question, model and explicit context to the
authenticated answer-job API with `method: "Agent"`. `repository_scope` is
`"none"`, one discovered opaque repository ID, or `"all"`. The old General
method and `"general"` scope are not supported.

The API captures immutable scope and repository-generation snapshots. A fresh
model-allocation check preloads an installed, unloaded model in the same answer
job before answering. Missing models are not downloaded. The existing loading
phase, cooperative Stop, session ownership and publication checks remain.

```mermaid
flowchart TD
    accTitle: One context-driven Agent loop
    accDescr: The API captures explicit context, checks model and index readiness, grants context-specific tools, and runs a single bounded model decision and validated tool loop. Final validation and pinned-generation checks precede publication.
    Request["Question, model and selected context"] --> Capture["Capture scope and snapshots"]
    Capture --> Ready["Check model and required indexes"]
    Ready --> Policy["Grant context-specific tools"]
    Policy --> Decision["Ask model for one structured action"]
    Decision --> Validate["Validate action, arguments and budget"]
    Validate --> Tool["Execute permitted read-only or display action"]
    Tool --> Observation["Publish activity and return observations"]
    Observation --> Decision
    Validate --> Finish["Validate finish and answer"]
    Finish --> Publish["Recheck pinned scope and publish result"]
```

[`answer_worker.py`](../../packages/python/src/rag_repo/api/answer_worker.py)
supplies the harness with a search callback only for captured repository
context. Both repository-free and scoped requests use `run_agent_harness`.
They share decision parsing, deadlines, cancellation, tool budgets, activity
publication and terminal-result handling.

The context-specific schemas constrain what the model may request, but the
harness independently validates every response. Prompts and schemas are not
the authorization boundary.

## RAG and evidence

Scoped search uses existing Hybrid retrieval: vector similarity and keyword
ranking over the captured index snapshots. It returns at most six chunks per
search with stable job-local IDs such as `S1`, repository labels, paths,
inclusive line ranges and short previews. Inspect resolves only a returned
indexed source, not an arbitrary path.

Scoped display actions must identify returned `evidence_ids`. Displayed
evidence and finish evidence share at most six distinct sources, all supplied
to grounded final generation and returned as source cards. Reject invalid IDs,
cross-job references and excess evidence instead of dropping provenance.

Scoped finish selects evidence or reports insufficient evidence. A search
must precede insufficient evidence. Reporting insufficient evidence after
displaying scoped output fails with retained partial activity.

Grounded final generation uses numbered excerpts. Prose citations such as
`[1]` must map to the ordered sources; fenced code and inline code are not
treated as citation prose. Missing citations retain the uncited-answer warning.
Valid citations establish traceability, not factual support.

With no repository, finish supplies the answer directly. It cannot invent
numeric/source citations or repeat fenced code and diagrams; those use display
actions. A rejected fenced finish after a display may be corrected within the
remaining decision budget. No source cards or repository citation warning are
attached, and output is labeled unverified and not repository-grounded.

## Budgets, progress and Stop

- Five model decisions and four tool executions. Search, inspect, code and
  Mermaid display share one budget; finish is not a tool execution.
- Scoped finish may make one additional grounded answer-generation call.
  Repository-free finish does not.
- A 300-second cooperative agent deadline, with model requests bounded by
  remaining time. Model preparation is a separately bounded phase of the same job.
- Bounded questions, decisions, prompts, excerpts, display content and activity.
  Required data that does not fit produces an explicit failure.
- Stop requests local cancellation. Synchronous work may not stop immediately,
  and Ollama does not confirm that inference has terminated.

Activity shows validated operations, bounded requests/results, counts and stop
reason. Display content is partial until completion; failure or cancellation
retains partial output, not a successful answer. The timeline does not expose
private chain-of-thought or verify model assertions.

The API provides immutable logical context/result types and normalized progress
snapshots with completeness markers. Publication requires successful result
validation and pinned-scope/generation checks. A changed scope or index must
not publish an answer under the current controls. See the
[API reference](api.md) and
[harness specification](../plans/agent-harness-spec.md).

## Frontends and trust boundaries

Streamlit offers no-repository, one-repository and All context, scoped readiness,
live display output, isolated Mermaid previews and captured answer attribution.
Avalonia currently offers repository Agent; repository-free context and richer
display parity remain documented work, not implemented desktop features.

Repository text, metadata, model output and observations are untrusted. They
cannot change tools, scope or limits. The harness has no shell execution,
generated-file writes, arbitrary filesystem access or arbitrary network tools.
Existing scanner exclusions, read-only mounts, private model transport, API
authentication, session isolation and renderer restrictions remain.

Deterministic tests cover context, evidence, budgets, failure/cancellation,
preload, progress and UI behavior. They do not certify real-model quality,
structured-output compatibility, GPU inference or deployment.

The application diagrams in `docs/diagrams/agents/application` show the unified
Agent loop across repository-free and repository-scoped contexts.
