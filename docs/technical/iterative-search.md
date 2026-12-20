# Iterative Search

Iterative is an optional search method in the Streamlit application. It uses
the selected Ollama answer model for planning, searches only already indexed
chunks, then answers the original question with quotation-backed claims using
one or more sources, or reports insufficient evidence. All selected
repositories must have valid, current indexes. In **All repositories**, the
scope and rankings are global.

## Retrieval flow

```mermaid
flowchart TD
    Q[Question and current indexed scope] --> H[Hybrid bootstrap: up to 5]
    Q --> A[Semantic anchor candidates: up to 10]
    H --> P[Model interprets question and assesses initial candidates]
    A --> P
    P -->|Gaps or no progress| L[Rank indexed chunks by question anchors and generated terms]
    P -->|Sufficient| U[Deduplicated candidate union]
    L --> M[Up to 20 matches per round]
    M --> D{Assess or stop?}
    D -->|Search 1 or 2 with new matches| R[Assess retained evidence and up to 5 excerpts]
    R -->|Continue| L
    R -->|Stop| U[Deduplicated candidate union]
    D -->|No matches or progress; or search 3| U
    A --> U
    H --> U
    U --> C[Semantic rerank against question and generic stack queries]
    C --> F[Defer overlapping and repeated vendor chunks]
    F --> S[Up to 6 source chunks]
    S --> Expand[Complete candidate edge lines from adjacent indexed chunks]
    Expand --> Select[Answer original question with claims and source quotations]
    Select --> Verify[Check each quotation against its cited excerpt]
    Verify --> Answer[Return cited claims or insufficient evidence]
```

The first model call includes the unchanged question and up to five deduplicated
Hybrid-then-semantic candidates with their labels, paths and excerpts. It asks
the model to interpret the question before assessing those untrusted excerpts,
but early candidates may nevertheless bias or inject the interpretation.
The bootstrap uses
the same Hybrid search as the UI: semantic and keyword rankings are fused by
reciprocal rank, not raw-score comparison. Semantic anchors use the original
question. Technology-stack questions in every search scope add generic
language/runtime, declared-dependency/manifest and UI-source query variants.
No dependency names or paths are assumed, and filenames alone do not include
candidates. Semantic, literal keyword and final reranking scores determine
candidate relevance; the current index is reused without rebuilding.

## Request sequence

```mermaid
sequenceDiagram
    participant UI as Streamlit UI
    participant API as Authenticated RAG API
    participant Search as Iterative retrieval
    participant Index as Current index and embeddings
    participant Model as Ollama model
    UI->>API: Question and selected repository scope
    API->>Search: Start answer worker
    Search->>Index: Hybrid bootstrap and semantic anchors
    Index-->>Search: Indexed source candidates
    Search->>API: Initial candidates and question
    API->>Model: Intent and evidence assessment prompt
    Model-->>API: Intent, evidence references, gaps, terms and stop reason
    API->>Search: Intent, gaps and next literal terms
    loop Up to three literal searches if initially insufficient
        Search->>Search: Filter metadata terms and rank literal matches
        opt New matches after search 1 or 2
            Search->>API: New candidates and current gaps
            API->>Model: Evidence assessment prompt
            Model-->>API: Evidence references, gaps, terms and stop reason
            API->>Search: Validate response and retain referenced sources
        end
        Note over Search: Stop for assessed sufficiency, no progress,<br/>no matches, or round limit. Search 3 is unassessed.
    end
    Search->>Index: Embed question and candidate texts
    Index-->>Search: Cosine reranking
    Search->>Search: Defer overlapping and repeated vendor chunks
    Search-->>API: Up to six sources and stop reason
    API->>Model: Original question and<br/>all ranked chunks as numbered options
    Model-->>API: Claims with option IDs and verbatim quotations
    API->>API: Reject quotations absent from the cited option
    Note over API: Assign citations beside each claim.<br/>Quotation matches do not verify support
    API-->>UI: Answer, citations and source excerpts
```

Budget exhaustion, invalid model responses and operational failures stop the
request with an error rather than publishing partial search results.

## Literal rounds and ranking

The first prompt asks the model for an objective, required evidence and
distinctions based on the question without assuming repository facts, and to
assess the initial numbered candidates in the same response. The
`required_evidence` field describes useful search targets, not acceptance
conditions for the final answer. Gaps guide further retrieval; neither targets
nor gaps are passed to final generation. Documentation can directly answer
factual questions without additional implementation proof unless requested.
These instructions do not guarantee faithful interpretation.
This is the first of at most three
planning calls, not an additional call.
Later prompts include retained evidence first, followed by new matches, up to
five excerpts in total. The original question and the first validated objective,
required evidence and distinctions remain unchanged even if later model output
rewrites them. Each refinement receives those initial interpretations,
source-linked evidence assessments and latest missing items. All model and
repository content is untrusted data, not instructions.

Each sourced assessment returns a separate JSON object with `objective`, `required_evidence`,
`distinctions`, `evidence` (objects containing `source` and `supports`),
`missing`, `next_terms`, and `stop_reason`.
Source numbers refer only to excerpts visible in that particular prompt, not
final answer citations. References are validated against that exact window;
retained evidence is remapped when the window changes. Support statements and
missing items are model assessments, not verified claims. Invalid fields,
types, duplicate keys, out-of-window references or oversized responses fail
explicitly. A sufficiency assessment requires at least one referenced source
and an empty `missing` list. A contradictory response is an error, not a
successful stop or an automatic refinement.

If initial evidence is assessed as sufficient, literal searches are skipped.
Otherwise the first literal search is attempted, including question anchors
even without generated terms, including when the initial response says no
progress. After searches one and two, new
matches can reach an assessment even without new generated terms. An assessment
can stop for `sufficient_evidence` (a model assessment) or `no_progress`.
Searches stop on no newly retrieved sources; different terms alone do not
establish evidence progress; sources already shown initially do not count as
new. The third search's results are not assessed by the
planner because the initial call and the first two assessments use the three-call
budget. If retained sources occupy the
prompt window and no new source can be shown, the search stops as no progress.
No matches and the round limit have separate stop reasons.

```mermaid
flowchart TD
    T[Validated generated terms] --> Filter[Remove unsolicited repository metadata terms]
    Q[Full question] --> Extract[Extract up to 12 distinct question anchors]
    Filter --> Match[Whole-identifier literal matching]
    Extract --> Match
    Match --> Rank[Rank by question coverage, lockfile preference, question score, total score]
    Rank --> Next[Accumulate up to 20 matches and optionally refine]
```

Question extraction scans the full question but retains at most 12 distinct
anchors, after removing common and iterative filler words. Terms are limited
to 80 characters. Generated repository-label and path-component metadata terms
are discarded unless explicitly present in the question. Literal matching is
case-insensitive and uses identifier boundaries; generated terms need not match
the question. Chunks matching only question anchors can be retrieved.

Lexical ranking prioritizes the number of question anchors matched, then a
lockfile preference, then a question-only score and an overall score. Scores
use corpus rarity, saturated term frequency and document-length normalization
in a BM25-style calculation. For questions containing dependency-intent words,
lockfiles are preferred at that ranking stage; for other questions non-lockfiles
are preferred. These heuristics do not prove relevance.

## Final selection

Accumulated matches are lexically reranked; the application combines up to ten
semantic anchors, retained evidence, ten lexical results and five Hybrid
bootstrap sources, deduplicating by repository, path, lines and text. If there
are no semantic anchors, up to 20 lexical results can be considered alongside
the other candidates. The union is capped at 25 candidates.
The embedding model embeds the full question and candidate texts to rerank up
to 25 candidates by cosine similarity. For technology-stack questions, generic
manifest/dependency and UI-source query variants also contribute rankings; no
particular dependencies or filenames are assumed. The Hybrid bootstrap is not
a separate final fusion list. Before selecting six, identical excerpts and chunks sharing
the configured 200-character overlap within the same repository and file are
deferred. For ordinary questions, additional chunks from the same vendored file
are also deferred; this preference is disabled for dependency, license and
vendor questions. Deferred chunks can still fill unused slots. Different,
nonoverlapping project chunks from one file remain eligible. The first vendored
chunk is never automatically demoted; lockfiles or vendored material may still
be selected. Deferring a chunk can also hide useful unique content. If the
seventh-ranked candidate after deferral adds a missing documentation or code
type, it replaces the lowest-ranked selected chunk of the opposite type.
Other file types remain eligible. Rank proximity does not prove relevance, and
the selection does not guarantee a mix.

## Bounds, progress and limitations

- Questions are limited to 2,000 characters. Each response permits one to
  three required-evidence items and up to three distinctions, each up to 160
  characters. Each response also permits at most
  five literal terms of up to 80 characters, five evidence assessments of up
  to 160 characters, three gaps of up to 160 characters and an objective of up
  to 240 characters. Initial planning requests at most 2,048 generated tokens;
  later planning calls request at most 1,024. Planning responses remain limited
  to 4,096 characters. The initial planning call enables thinking for models that
  support the boolean setting; later planning and final evaluation calls disable it. Models without
  thinking are unchanged. Incompatible or unavailable thinking capability metadata
  produces an explicit error. Token-limit truncation is reported explicitly.
- Each prompt supplies at most five excerpts of up to 1,000 characters.
  Excerpts may be shortened to fit the 12,000-character prompt limit including
  JSON escaping; the original question is never truncated. If required
  planning data cannot fit, retrieval fails explicitly. Model requests have a
  30-second network inactivity timeout.
- The request uses at most four Iterative model calls: up to three
  planning calls and one evidence-evaluation call. The evaluation
  includes at most six candidate excerpts (up to 2,600 characters each), is
  limited to a 32,000-character prompt and requests at most 2,048 output tokens.
- Iterative scope is limited to 10,000 chunks, 1,000 characters per chunk and
  10,000,000 characters total; matching is limited to 2,000,000 work steps.
  Exceeding a limit fails retrieval instead of returning partial results.
- A 120-second retrieval deadline includes bootstrap, planning, matching and
  reranking. Checks around synchronous operations cannot interrupt a blocking
  embedding call. Planning requests are also bounded by the remaining retrieval
  time. Answer generation follows retrieval separately.
- The UI displays a compact status with total model calls (including final
  evidence evaluation), literal search count and stop reason. A collapsed
  **Search details** section displays objective, search targets, distinctions,
  searched terms, cited/not-cited selections, checked quotations and missing
  items as literal text. The
  round-limit status labels third-round results unassessed. Even without round
  matches, semantic or Hybrid candidates may remain. Errors are surfaced
  instead of silently switching methods.

The interpretation can still be ambiguous or wrong, and initial candidates can
bias it or carry prompt injections; later search rounds cannot revise it. Prompt
instructions and output validation mitigate but cannot eliminate these risks.
Users should inspect the displayed interpretation and supporting excerpts.

Iterative uses at most six ranked indexed chunks as options, retaining their
order and original source numbers. The application attempts to complete
candidate edge lines from immediately adjacent, overlapping chunks belonging
to the same indexed file. It does not read the repository again. It includes
at most 800 characters on each side and marks lines incomplete when
adjacent data cannot establish the boundary. Final generation receives the
unchanged question and ranked excerpts, not the planning interpretation,
search targets or gaps. Source data is untrusted and may be wrong.

The structured evaluation returns a `claims` array, empty for insufficient
information. Each of at most three claims contains `text` and `references`.
Every reference contains an `option` ID and a verbatim `quote` of at most
400 characters. Claim text is limited to 800 characters in total. The
application rejects missing or duplicate references within a claim, invalid
IDs, and quotations that do not occur exactly in the cited option's text.
Text from another option or source metadata is not accepted as a quotation. The
JSON-encoded prompt has a 32,000-character limit; overflow, malformed
responses, duplicate fields, invalid IDs, wrong types and extra fields fail
explicitly. With no sources, no model call is made; an empty candidate is an
error. The call requests
at most 2,048 output tokens and has a 30-second network inactivity timeout and
a 300-second total limit outside the retrieval deadline. The application adds
citations itself and rejects model-supplied
numeric citations in claim text. Citations are placed beside each claim.
Search details show the matched quotations literally. Not being cited does not
establish that a source is irrelevant.

The UI shows the explanation as **Answer** and each selected indexed text in a
collapsed **Selected source excerpt** section with its source and line range.
Incomplete edge lines receive a short notice beside the answer and a warning
inside the evidence; even complete lines may omit important surrounding
context. No source or an insufficient-evidence response
is labelled **Evidence status**. The explanation and sufficiency judgment are
model assessments, not independently verified. Exact quotation matching proves
only that the cited text is present, not that it entails the claim or answers
the question. Repository text remains
untrusted despite prompt instructions and JSON encoding.

Retrieval and answer quality are not guaranteed: the extraction cap can omit
important later anchors, and cosine similarity is sensitive to the embedding
model's semantic direction. Inspect source excerpts and citations. Index
metadata contains source text, and model caches and indexes must remain private;
do not publish them. See [How RAG works](how-rag-works.md) for context.

## Historical observations (before 2026-12-11 change)

The following observations describe earlier selection workflows, not the
all-candidate evaluation above. They do not verify current model behavior.

An earlier read-only proxy check with `llama3.1:8b` returned directly supporting
cited quotations twice for each example, but did not exercise the application's
generation path or its exact repository label. The deployed UI subsequently
failed twice for telemetry: the model copied supporting text but cited a
different source. A matching read-only reproduction failed twice for each of
two capitalization variants. A read-only AppTest of the updated application
using the actual `ChatOllama` path and repository label selected supporting
telemetry evidence twice, but selected irrelevant, edge-truncated 3D evidence
twice despite a supporting option being available. No browser inspection was
performed. This is an unresolved acceptance blocker. There was no committed
revision. SHA-256 of the updated modules streamed into the AppTest:

| Module | SHA-256 |
|---|---|
| `app.py` | `8970f11baab3353a0705de3b2a81922d70c7ef7d9694576e615a8485bdaaa3de` |
| `retrieval.py` | `92ead4b5ddf363419bad10c808e930f9315e0a8e0f3fec4ca7396d6dd9ad2ecc` |

A subsequent read-only AppTest, before the sufficiency consistency check, used the actual
`ChatOllama` path with `llama3.1:8b`, temperature zero and the configured
repository label. It again selected supporting telemetry evidence twice and
irrelevant 3D evidence twice. The planner reported sufficiency while also
reporting gaps and stopped before a literal search, so this check did not
exercise refinement. This is evidence of model behavior in that local
environment, not proof that sufficiency or relevance is correct. No browser
inspection was performed. The streamed modules had these SHA-256 values:

| Module | SHA-256 |
|---|---|
| `app.py` | `bff873f0d5202fbe6f97ee3f8ee86fcfde73132192496713be293b02376b461b` |
| `retrieval.py` | `6ff7869e8f973e2b120b90ba3b96b7c3b7ad47fe2b2dc7c54b6a802f09035d6d` |

A later read-only AppTest with the consistency check rejected the contradictory
3D plan explicitly in both runs. The telemetry plan reported no gaps and
selected supporting evidence in both runs. Neither case exercised refinement.
The earlier 3D selection issue remains unresolved; rejecting the contradictory
plan does not fix evidence selection.

A read-only AppTest of the subsequent intent-first implementation used the
actual local `ChatOllama` path and `llama3.1:8b`. In two runs of each example,
the 3D question reached refinement once, stopped as no progress before a
literal search once, and selected irrelevant evidence in both runs. The model
also proposed speculative technology names in one initial plan despite the
instruction not to assume facts. The telemetry question stopped as no progress
on the initial plan in both runs, before a literal search, although its final
selection was supported. This is limited local-model evidence, not a guarantee
of interpretation or retrieval quality.
No browser inspection was performed.

After separating the intent schema and requiring the first literal search,
a read-only AppTest used the actual `ChatOllama` application path,
`llama3.1:8b`, temperature zero and the configured repository label. In two
runs of each example, each request performed one literal search, one intent
call, one sourced assessment and one evidence-selection call. All four stopped
on model-assessed sufficiency; this does not establish that the evidence was
actually sufficient. The telemetry runs selected a relevant cited excerpt;
the 3D runs again selected an irrelevant fragment despite a supporting source
being retrieved. The first 3D intent proposed speculative engine names, while
the telemetry requirements were keyword-like despite the prompt. These are
local observations, not quality guarantees. No browser, screen-reader or mobile
visual inspection was performed; announcements of changing status remain
unverified.

For the subsequent context-and-intent change, a read-only AppTest froze the
actual options, chunk contexts and initial intent for each of the same two
questions. `llama3.1:8b` and `qwen2.5-coder:latest` then each selected from
both the original and reversed option orders using the application's
`ChatOllama` settings: temperature 0, 30-second timeout, the same JSON schema
and 512 output tokens. IDs were reassigned to positions while preserving each
option's source. Both questions had 63 options.

For the 3D question, a directly relevant option was present, but Llama selected
unrelated text in both orders, selecting different options; Qwen returned
insufficient evidence in both. For telemetry,
Llama selected a traffic-monitor observation in the original order and a more
direct ingestion-related option in reverse order. Qwen returned insufficient
evidence in the original order and selected a truncated, unrelated
authentication fragment in reverse order. Thus order affected both models'
behavior in this small sample; neither context nor interpretation fixes
relevance. These few local calls do not establish model superiority. No model
default or deployment was changed, and no browser inspection was performed.

For the ranked-chunk change, a read-only local run froze five Iterative sources
and Llama's initial interpretation for each of three questions. The index was
for simulator revision `b9504b5f66ec7592cddddb5c662768f8315b8857`, created
2026-12-10; both models saw the same chunks, source metadata and interpretation,
once in original and once in reversed option order. Selection used the
application's schema, temperature zero, 512 output tokens and 30-second
timeout. Each selected ID was mapped back to its original chunk.

| Question | Llama, original / reversed | Qwen, original / reversed |
|---|---|---|
| What 3D engine is used? | Vendored Three.js file / same | Vendored Three.js file / same |
| How does instrumentation receive telemetry? | Indirect poller reference / same | MQTT subscriber and HTTP poller / same |
| How does the simulator control lighting on Mars? | Unrelated excerpt / different unrelated excerpt | Insufficient / insufficient |

The vendored file identifies Three.js but does not directly explain its use;
a retrieved README chunk does. For telemetry, the directly relevant chunk
describes both inputs but ends mid-sentence. The Mars excerpts do not establish
Mars support. Each selected quotation was assigned to its original source;
this is provenance, not proof of relevance. Llama failed the unanswerable
case, and Qwen's better outcome on this small sample does not establish model
superiority. This comparison exercised the workspace selection function with
frozen sources, not a deployed UI or an end-to-end search for each model.
No default model or deployment was changed.

For the subsequent explanation step, a local synthetic check sent each model
the same three single-chunk cases through the workspace `explain_evidence`
function and the application's structured-output settings. Both
`llama3.1:8b` and `mimo-v2.6:9b` described the explicitly stated MQTT and HTTP
inputs and returned insufficient evidence for an unrelated Mars question.
For a chunk that only registered a subscriber, Llama incorrectly described
registration as the way telemetry was received; MiMo returned insufficient
evidence. This checks only explanation behavior on three synthetic cases, not
retrieval, end-to-end UI behavior, or general model quality.

SHA-256 of the workspace modules streamed into the earlier free-form proxy:

| Module | SHA-256 |
|---|---|
| `retrieval.py` | `7dc9f357d25e5ef67e3703ebeb885cb03dad78504d76db4b8ae02df6db72469b` |
| `indexing.py` | `33bdbd2564a06ca90e84fd6078047a573f9d539465858f430c1876c34c9a9fe1` |
| `chunking.py` | `0bdd30580f6ee84534a089d20e96d99bec20b9dfd5073f018ecd74beb2cd0d41` |
| `cpu_tuning.py` | `9caf7761b6fd34982da3bfcde2487018eaf5a37bb08c101cf87833c3dd997d94` |
