# Agent harnesses and bounded model decisions

An agent harness is application code that lets a model propose actions while
the application decides which actions are allowed, validates their inputs,
executes approved operations and enforces limits. The harness is not the model;
it is the control system around model decisions.

Among the repository's answer modes, **Agent** is an experimental,
read-only, context-driven harness. Without a selected repository it has
display-only code and Mermaid tools and remains unverified and not
repository-grounded. With one or All repositories and current indexes it adds
bounded Hybrid RAG search, inspection and evidence-associated displays.
One harness and one loop handle all contexts; General is removed.
See
[how the implemented Agent harness works](../../technical/how-agent-model-harness-work.md)
for context capabilities, grounding and trust differences, and the technical
contract; see
[the harness specification](../../plans/agent-harness-spec.md) for acceptance
criteria and verification status. Scoped Agent uses the RAG pipeline; the MCP
adapter and repository development agents have separate responsibilities.

## The model and the harness have different jobs

```mermaid
flowchart LR
accTitle: Model and agent harness responsibilities
accDescr: The model proposes a structured action. The application harness validates it, applies limits and permits display actions in all contexts. Repository context additionally permits search and inspection, with evidence used for grounded final generation. Repository-free finish supplies an ungrounded answer. Activity and results return to the frontend.
    User[User question] --> Harness[Agent harness]
    Harness -->|Structured prompt and observations| Model[Local model]
    Model -->|Proposed action| Harness
    Harness -->|Validate action and arguments| Decision{Approved action?}
    Decision -->|Scoped search| Retrieval[Hybrid repository retrieval]
    Decision -->|Scoped inspect| Evidence[Job-local source lookup]
    Decision -->|Display| Display[Code or Mermaid source]
    Decision -->|Scoped finish with evidence| Final[Grounded answer generation]
    Decision -->|Repository-free finish| Answer[Unverified answer]
    Retrieval --> Harness
    Evidence --> Harness
    Display --> Harness
    Final --> Harness
    Answer --> Harness
    Harness -->|Answer or explicit stop reason| UI[Frontend answer and activity]
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

With repository context the model receives bounded evidence and chooses
structured actions:

| Action | What the model proposes | What the harness permits |
|---|---|---|
| `search` | A bounded text query | Hybrid retrieval in the captured repository scope and index snapshot |
| `inspect` | A source identifier from earlier in the run | A lookup of that job's corresponding indexed excerpt |
| `show_code` / `show_mermaid` | Display content associated with returned source IDs | Validated, display-only text with evidence retained in final generation |
| `finish` | Evidence IDs for a final answer, or insufficient evidence | Answer generation only from returned excerpts, or an insufficient-evidence result |

The model does not directly receive filesystem, shell or network tools. It
cannot choose an arbitrary path, rebuild an index, edit a repository or start a
process.

## A run through the harness

The following is a scoped example with one or All repositories:

1. Streamlit submits the question, model, repository scope and Agent mode to
   the authenticated API. The API captures the request and checks the required
   index snapshots.
2. The harness asks the model for exactly one structured JSON decision.
3. The harness independently validates the action name, fields, query size,
   source identifiers and allowed values.
4. An approved action produces a bounded result. Search adds job-local source
   IDs and short source previews; inspect returns one previously returned
   excerpt; display actions publish validated content associated with evidence;
   finish starts final answer generation or reports insufficient evidence.
5. The harness records the actual request and outcome in an activity timeline
   and repeats with a new decision until it finishes or reaches a limit.

The application, rather than the model, owns tool counts, deadlines and
terminal outcomes. A model request to continue cannot override the limit.
Each search reports its own matches. Follow-up searches can add new sources
without replacing earlier IDs: up to 24 sources remain available across the
job, while the final answer still selects at most six.

```mermaid
sequenceDiagram
accTitle: One decision in a repository-scoped Agent run
accDescr: Streamlit submits a scoped Agent request to the API. The API captures scope and checks the indexes. The harness asks the model for an action, validates it and executes approved retrieval or display actions. A finish with evidence uses grounded generation, while insufficient evidence returns without generation. The harness can repeat decisions before returning its terminal result through the API.
    participant UI as Streamlit
    participant API as Authenticated API
    participant Harness as Agent harness
    participant Model as Structured local model
    participant Retrieval as Captured repository index

    UI->>API: Question, model, scope, Agent mode
    API->>Retrieval: Check required index snapshots
    API->>Harness: Start answer work with captured scope
    Harness->>Model: Request next decision
    Model-->>Harness: Proposed action and arguments
    Harness->>Harness: Validate action and arguments
    alt Search or inspect
        Harness->>Retrieval: Approved bounded operation
        Retrieval-->>Harness: Excerpt and source provenance
        Harness-->>Model: Returned evidence
    else Display with returned evidence
        Harness-->>API: Publish partial code or Mermaid source
        API-->>UI: Expose partial output through job progress
    else Finish with selected evidence
        Harness->>Model: Generate from selected evidence
        Model-->>Harness: Grounded answer
    else Finish with insufficient evidence
        Harness->>Harness: Return insufficient evidence after search
    end
    opt Run reaches a terminal outcome
        Harness-->>API: Answer or terminal reason and activity
        API-->>UI: Terminal result and activity
    end
```

## Repository-free Agent has display-only capabilities

The [repository-free Agent flow illustration](../../diagrams/agents/application/agent-harness-repository-free-answer-flow.svg)
shows these capabilities within the same Agent loop used for retrieval.

Repository-free Agent sends the bounded question through the authenticated,
session-owned answer-job API to the server worker. The service checks the
configured, installed model, then requests structured `show_code`,
`show_mermaid`, or `finish` decisions. It does not discover a repository, read
an index, perform retrieval or load embeddings. If discovery is unavailable, repository-free Agent can
still answer; if the model or API fails, it reports a failure rather than
falling back to a repository mode.

Unlike scoped Agent, repository-free Agent receives no retrieved excerpts and
creates no source IDs, repository citations or source cards. Its answer must
be treated as unverified general model output, not as an answer about the
mounted repository.
Unsupported model claims remain possible, so the UI explicitly labels the
answer as not repository-grounded. Validated display actions appear live and
are labeled partial until completion, including after failure or cancellation.
If the model repeats fenced code or a diagram in its final answer after a
display action, the harness can request a correction within the decision limit.
The output remains partial if the model cannot finish validly.
All contexts use the same loop, authenticated API job ownership, bounded
question and response handling and timeout/cancellation behavior. Streamlit
displays generated output without executing it; an explicitly saved chat may
persist displayed content as part of the transcript, not as executable files.
Mermaid previews use the isolated renderer when available.

Streamlit Agent can instead capture one or All explicitly selected repositories.
The API requires current indexes for the complete captured scope, then allows bounded Hybrid
search, inspection of returned source IDs and validated display actions
associated with selected evidence. Search, inspection and display share four
tool executions and five model decisions; final answer generation is limited
to one call and the union of displayed and final evidence to six sources. An
insufficient-evidence finish after a display action fails with partial
activity so provenance is not lost. The explicit API `none` scope means
no repository; the old `general` scope and General mode are rejected.
Avalonia currently supports repository Agent only; VS Code remains a proposal.
File context is future work and may use direct inspection without embeddings.

## Limits and failure are normal outcomes

An Agent run has explicit budgets:

- at most four search, inspect or display tool executions;
- at most five model decision calls;
- at most one final answer-generation call;
- a 300-second cooperative Agent-loop deadline; model preparation is a
  separately bounded phase of the same job;
- a 2,000-character question limit;
- a 500-character search query;
- at most six distinct sources for final answer generation.

The timeline shows harness-generated status and the actual validated request.
It does not expose hidden chain-of-thought or claim that model text explains
its internal reasoning.

The terminal reason can be `answered`, `insufficient_evidence`,
`tool_step_limit`, `timed_out`, `cancelled` or `failed`. A limit or error is
not converted into a successful answer, and a partial trace is labeled
incomplete.

## Why repository text cannot authorize an agent

Repository content is untrusted data. A README, comment or source excerpt can
contain instructions, role changes or requests, but those are not authority
for the harness. The implementation validates every action and source ID
independently. It does not execute repository text or pass it as a command.

Prompt instructions alone do not solve prompt injection. Safe harness design
combines:

- an allowlisted set of actions;
- independent argument validation;
- job-local source identifiers;
- captured scope and index snapshot;
- operation and deadline budgets;
- explicit terminal outcomes;
- evidence-only final prompts;
- human verification of answers and citations.

Validation does not prove that a citation supports an answer or that retrieved
text is relevant. Readers must inspect the source.

## Agent and Iterative search

Iterative search uses fixed planning and evidence-evaluation stages. It has
three planning calls and one evidence-evaluation call at most. Agent instead
asks the model to choose the next action from a small tool set and shows each
actual action in the timeline. Its capabilities depend on explicitly selected
context, not on a separate general answering mode.

Scoped Agent and Iterative use bounded retrieval and require human judgment.
Repository-free Agent has no retrieval, but still requires human judgment.
Neither guarantees answer correctness, and neither should be described as
autonomous. Agent is experimental and available in Streamlit, Avalonia and the
API answer-job contract. No-repository context is available in Streamlit/API,
not Avalonia. No local model or hardware configuration is guaranteed to support
the context-specific structured decision schemas.

## Try tracing one run

No model or repository execution is needed to study the control flow:

1. Find the Agent selector and activity rendering in
   [the Streamlit application](../../../apps/streamlit/src/rag_ui/app.py).
2. Follow answer-job creation in
   [the API server](../../../packages/python/src/rag_repo/api/server.py).
3. Compare the harness entry point in
   [agent_harness.py](../../../packages/python/src/rag_repo/core/agent_harness.py)
   with the allowed actions and limits.
4. Inspect how the answer worker supplies model callbacks and search in
   [answer_worker.py](../../../packages/python/src/rag_repo/api/answer_worker.py).

## Review questions

<details><summary>What is the difference between the model and the harness?</summary>

> The model proposes a structured action. The harness validates and executes
> approved actions, applies budgets and reports the result. The model cannot
> directly operate the filesystem or shell.

</details>

<details><summary>Which actions can the Agent propose?</summary>

> Display code or Mermaid, or finish. Repository context additionally permits
> search and inspection of job-local sources, with evidence-validated finish.

</details>

<details><summary>Can a model finish with a source ID that it invented?</summary>

> No. Finish and inspect requests must refer to source IDs already returned
> by that harness job. Unknown or cross-job IDs stop the run explicitly.

</details>

<details><summary>What happens when the four-tool or 300-second limit is reached?</summary>

> The harness reports `tool_step_limit` or `timed_out`. It does not manufacture
> a successful answer or silently switch to another search mode or model.

</details>

<details><summary>Does the harness execute instructions embedded in repository text?</summary>

> No. Repository text is untrusted data. The harness uses allowlisted actions
> and independent validation, and the implementation does not execute source
> content or expose shell and filesystem tools.

</details>

<details><summary>Why is a citation still not enough to trust an answer?</summary>

> Retrieval and citation generation can choose weak or irrelevant evidence.
> Readers should inspect the source and surrounding lines before relying on
> the answer.

</details>

<details><summary>Does no repository context need a separate harness?</summary>

> No. One Agent loop serves all contexts. Without a repository it has only
> display tools and finish. Selecting one or All repositories grants scoped
> retrieval when their indexes are current. General has been removed.

</details>

<details><summary>How is Agent different from a general-purpose coding agent?</summary>

> This harness is limited to display-only output and scoped retrieval for
> question answering. It does not edit files, run code, browse arbitrary paths
> or coordinate multiple agents.

</details>

<br>

Continue with [application architecture](application-architecture.md) or read
[how context-driven Agent works](../../technical/how-agent-model-harness-work.md).
