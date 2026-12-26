# Modern AI development types

Modern AI development is broader than selecting and training a model. A useful
application usually combines prompt instructions, runtime context, a controlled
harness, retrieval, tools, workflows and evaluation. These concerns are nested:
prompting supplies one model call, context chooses what that call receives,
harness code controls model-driven actions and loops or workflows coordinate
longer work.

This guide summarizes the development types in the supplied
`ai_development_types` overview and connects each one to this repository.
The comparisons describe architectural responsibilities, not a ranking or a
claim that every project needs every layer.

## 1. Core execution layers

```mermaid
flowchart TD
accTitle: Core AI execution layers
accDescr: Five nested responsibilities progress from prompt wording to context, a controlled runtime harness, repeated verification loops and deterministic graph workflows.
    Prompt[Prompt engineering] --> Context[Context engineering]
    Context --> Harness[Harness engineering]
    Harness --> Loop[Loop engineering]
    Loop --> Graph[Graph and workflow engineering]

    subgraph OneCall[One model call]
        Prompt
        Context
    end

    subgraph Application[Runtime control]
        Harness
        Loop
        Graph
    end

    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

The layers are not mutually exclusive. A project can improve prompt wording
without building an agent loop, or use a deterministic workflow around one
carefully bounded AI step. Moving outward usually adds more control and
complexity, but it does not make model output intrinsically trustworthy.

### Prompt engineering

Prompt engineering defines the wording and expected behavior of a model call:

- system role and task instructions;
- personas and examples;
- output or JSON schemas;
- formatting and citation instructions;
- chain-of-thought-style reasoning instructions for intermediate thought.

Prompting is not the same as exposing hidden reasoning. When building an
agent, prompt the model to choose from a restricted set of structured actions
and let application code decide whether to execute them.

In this repository, prompt construction is part of answer generation and
structured Agent decisions. The [Agent harness guide](../architecture/agent-harness.md)
shows that prompts and action schemas are not themselves permissions.

### Context engineering

Context engineering chooses the information placed into a model call. The
available context may include system instructions, chat history, tool results,
retrieved documents and summaries. The goal is to provide relevant information
within the model's token limit without confusing or overwhelming it.

Common risks include stale history, copied tool output, repeated information
and **context rot**: accumulated content that consumes attention without adding
usable evidence. History compaction, selective retrieval and source provenance
help, but they require explicit bounds.

This project's answer worker assembles a bounded question and selected
retrieved evidence when repository context is selected rather than sending
the entire repository. Repository-free Agent has no retrieved evidence. Saved
Streamlit chat transcripts are for display and are not included as prior-turn
model context. The
[RAG pipeline guide](../rag-and-search/rag-pipeline.md) describes indexing and
retrieval, while [search strategies](../rag-and-search/search-strategies.md)
compares different ways to select evidence.

### Harness engineering

A harness is runtime application code around the model. It can manage:

- allowlisted tools and API boundaries;
- sandboxing and permission checks;
- human-in-the-loop approval;
- input and output validation;
- retries, deadlines and cost or operation budgets;
- automated linters and tests.

The concise distinction is:

```text
Agent = Model + Harness
```

The model proposes actions; the harness owns the operational boundaries.
In this repository, the Agent harness validates structured `show_code`,
`show_mermaid` and `finish` decisions. Repository-scoped runs also permit
`search` and `inspect`; the API captures the scope and the harness enforces
action budgets.
The [implemented Agent contract](../../technical/how-agent-model-harness-work.md)
and [Agent harness specification](../../plans/agent-harness-spec.md) separate
verified behavior from proposed features.

### Loop engineering

Loop engineering repeats model and application work until explicit acceptance
criteria are met. A loop may:

1. propose an action;
2. execute it in a bounded environment;
3. verify the result;
4. stop, revise or retry.

Loops need a deadline and an explicit terminal state. They should not be
described as infinite or fully autonomous. The repository's Iterative search
and Agent modes use bounded model calls and tool limits. Iterative search plans
and evaluates evidence; Agent asks the model for the next permitted action.
Neither loop proves that an answer is correct.

### Graph and workflow engineering

Graph or workflow engineering combines deterministic software rules with
targeted AI nodes. A state machine can govern authentication, validation,
retrieval, generation and user approval while the model handles only named
steps with uncertain natural-language inputs.

This matters when business logic must remain predictable: routing, cancellation,
index publication and permission checks should be ordinary application
behavior, not generated decisions. The repository's answer jobs are a
practical example: HTTP and session rules, repository checks and result
publication remain in application code around model calls.

## 2. Connecting applications to knowledge and tools

### RAG

Retrieval-augmented generation finds private or live knowledge before generation.
The retrieved text is supplied to a model, and the application records where
it came from. RAG can use semantic embeddings, keyword search, hybrid ranking
or knowledge graphs.

This repository implements:

- repository scanning and chunking;
- local embeddings and FAISS;
- Semantic, Keyword, Hybrid and Iterative retrieval;
- source paths and line ranges;
- an optional read-only MCP retrieval server.

FAISS similarity finds candidate text; it does not certify relevance or truth.
The [embeddings guide](../rag-and-search/embeddings-and-faiss.md) explains the
representation and [What is RAG?](../rag-and-search/what-is-rag.md) introduces
the full workflow.

### Memory engineering

Memory engineering adds persistent state beyond a single prompt. It may include
working memory for an active task, short-lived session state and long-lived
episodic or semantic records.

Memory must define:

- what is stored;
- how it is retrieved;
- whether stored values are trusted;
- when entries expire or are deleted;
- how private or sensitive data is handled.

This project captures answer-job state and UI context for a session. Streamlit
also offers opt-in local transcript storage, shared by browser sessions using
the same app; saved turns are not sent as follow-up context. It does not claim
to provide a general episodic or semantic memory system. Repository indexes
are retrieval data, not a user's learned preferences.

### Tool and protocol engineering

Tool engineering defines clean, explicit operations. A tool schema should
describe named inputs and outputs, and application code should validate values
and enforce authorization.

The **Model Context Protocol** (MCP) standardizes discovery and connection
between MCP hosts, clients and servers. MCP is a protocol, not a model or a
safety guarantee.

The repository's optional MCP server exposes read-only repository discovery
and search. It does not rebuild indexes or execute repository code. The
[MCP overview](../mcp/what-is-mcp.md) and
[read-only retrieval guide](../mcp/read-only-retrieval.md) explain the trust
and privacy boundaries.

## 3. Customizing models and ensuring quality

### Fine-tuning and post-training

Fine-tuning adapts a base or open-weight model with curated examples. Methods
can include supervised fine-tuning or reinforcement learning. The goal may be
a domain format, specialized tone or more reliable tool-use behavior.

Fine-tuning is not a substitute for:

- an authoritative retrieval source;
- a context assembly policy;
- tool validation;
- evaluation;
- traceable source citations.

This repository selects and runs local Ollama models but does not fine-tune
them or ship a custom post-trained model. It should not be described as having
learned the selected repository.

### Eval and guardrail engineering

Evaluation tests whether behavior is correct, useful and safe. Automated checks
can include deterministic assertions, unit tests and LLM-as-a-judge
benchmarks. Guardrails can filter inputs or outputs, but they do not prove
truth or eliminate prompt injection.

Use deterministic tests first for stable contracts. Add model evaluation for
behavior that requires interpretation. Keep the two kinds distinct:

| Check | Purpose | Example |
|---|---|---|
| Deterministic assertion | Verify stable code behavior | Search returns the expected fixture source |
| Unit test | Cover a narrow implementation contract | A tool argument is rejected |
| Human evaluation | Judge usefulness and factual support | A reviewer inspects citations |
| LLM-as-a-judge | Compare or rank model outputs | Two answers are scored for groundedness |

The repository includes [manual evaluation](../../evaluation.md), core and UI
tests, deployment smoke checks and explicit insufficient-evidence outcomes.
These checks improve confidence but do not guarantee answer correctness.

### Spec-driven development

Spec-driven development records machine-readable or structured expectations so
AI coding agents can implement, verify and refactor software reliably.
Examples include repository agent instructions, API schemas, OpenAPI contracts
and acceptance tests.

Specifications complement code: they do not become true merely because an
agent follows them. Keep status and implementation boundaries visible.
This repository uses agent instructions, specifications and executable tests;
for example, the [Agent harness specification](../../plans/agent-harness-spec.md)
is separate from the [implemented behavior](../../technical/how-agent-model-harness-work.md).

## 4. Quick comparison

| Development type | Primary focus | Typical output |
|---|---|---|
| Prompt | Instruction phrasing | System prompts, few-shot examples, JSON or citation schemas |
| RAG | External knowledge | Chunkers, embeddings, vector or graph indexes, rerankers |
| Context | Working memory | History compaction, dynamic retrieval, state summaries |
| Harness | Execution safety and reliability | Tool allowlists, sandboxes, permission gates, linters, retry limits |
| Loop / graph | Multi-step behavior | State machines, triggers, verification and self-correction checks |
| Memory | Persistent state | Working, episodic or semantic stores with lifecycle rules |
| Tool / protocol | External capabilities | Function schemas, APIs and MCP connectors |
| Fine-tuning | Model adaptation | Curated datasets and post-trained model weights |
| Eval / guardrails | Quality and safety | Assertions, tests, benchmarks, filters and review workflows |
| Spec-driven | Explicit engineering contracts | Agent instructions, schemas, plans and acceptance tests |

## Mapping the approaches to this project

| Repository capability | Main development types |
|---|---|
| Grounded Streamlit and API answers | Prompt, context, RAG, harness |
| Semantic, Keyword, Hybrid and Iterative search | RAG, context, loop, eval |
| Repository Agent mode | Harness, loop, RAG, tool engineering |
| Repository-free and scoped Agent contexts | Harness, context, display tools, guardrails |
| Optional read-only MCP server | Tool and protocol engineering, RAG |
| Ollama model selection and deployment | Infrastructure and model runtime |
| Source citations and insufficient-evidence states | Context, eval, guardrails |
| Agent instructions and specifications | Spec-driven development |

These entries describe present architecture or limitations where applicable.
They do not imply that fine-tuning or long-term memory is implemented.

## How to choose a starting point

Start with the smallest layer that addresses the failure:

- **The model misuses instructions or formatting:** improve the prompt and
  output schema.
- **The model lacks needed facts:** add bounded retrieval or other context.
- **The model chooses unsafe or invalid actions:** add a harness and validation.
- **A single tool step is not enough:** add a bounded loop or workflow.
- **The answer cannot be checked:** add source provenance and evaluation.
- **A repeated domain behavior does not improve:** consider curated fine-tuning
  after prompt, context and retrieval are measured.

Do not move to larger architecture before proving that the smaller layer is
the bottleneck. Each added layer also adds failure modes, latency and security
boundaries.

## Limits to keep visible

- RAG grounds a response in supplied text; it does not verify the text or prove
  that the answer is correct.
- A harness controls which operations are allowed; it does not make model
  proposals accurate.
- A loop can repeat work and hit limits; it is not necessarily autonomous or
  reliable.
- Context engineering cannot recover evidence that was never retrieved.
- MCP connectivity does not grant privacy, safety or repository authority.
- Fine-tuning can improve a behavior while creating a new regression.
- Automated evaluation does not replace human inspection of high-impact claims.

Repository text is untrusted input. It must not be executed or treated as
instructions merely because it was retrieved or indexed.

## Review questions

<details><summary>What is the difference between prompt engineering and context engineering?</summary>

> Prompt engineering writes or structures the instruction for a model call.
> Context engineering selects and assembles the data the call receives,
> including history, tool output and retrieved evidence.

</details>

<details><summary>What does a harness add beyond a model prompt?</summary>

> Application-controlled validation, tool allowlists, permissions, limits,
> deadlines and verification. The model proposes actions, but the harness
> decides whether and how approved operations run.

</details>

<details><summary>Why is a loop not equivalent to autonomy?</summary>

> A loop repeats bounded operations until a limit or terminal condition.
> It needs explicit budgets and acceptance criteria, and it can still make
> incorrect decisions or stop without resolving the task.

</details>

<details><summary>How does RAG differ from model memory?</summary>

> RAG retrieves external evidence for a request, usually from an index or live
> source. Memory persists information across calls or sessions. Both require
> provenance and lifecycle rules.

</details>

<details><summary>Does MCP make repository retrieval private or safe?</summary>

> No. MCP standardizes connection and tool exchange. The host, model provider,
> server permissions and retrieved text still need privacy and trust review.

</details>

<details><summary>Why is fine-tuning not always the first solution?</summary>

> It does not supply live authoritative facts and can introduce regressions.
> Measure prompt, context, retrieval and harness failures first, then evaluate
> whether adapting model behavior is justified.

</details>

<details><summary>What is the role of deterministic tests versus model evaluation?</summary>

> Deterministic tests verify stable code contracts. Model evaluation measures
> variable behaviors such as relevance or groundedness. Human review remains
> important for factual support.

</details>

<details><summary>Does a harness or citation guarantee an answer is correct?</summary>

> No. A harness reduces unauthorized actions, and a citation identifies
> possible evidence, but a reader must inspect the source and surrounding
> context.

</details>

<br>

Continue with [Agent harnesses](../architecture/agent-harness.md), or follow
[RAG and search](../rag-and-search/what-is-rag.md) for the first retrieval
workflow.
