# Search modes and iterative retrieval specification

**Status:** Implemented for Semantic, Keyword, Hybrid and bounded Iterative
retrieval. Manual real-model quality comparison remains to be performed.

**First recorded in Git:** 2026-12-13

**Implementation:** Already recorded as implemented by 2026-12-13; iterative
search has since been revised.

## Goal

Let users choose how the assistant finds repository evidence for a question.
Support exact identifiers as well as conceptual questions, and explore a
bounded, Claude Code-like search-and-refine workflow without giving the model
shell access or changing the configured Ollama model.

Today the API uses the shared core to search published FAISS indexes, and the
Streamlit UI submits the selected method through the HTTP API. Technology-stack
questions add generic language/runtime, declared-dependency/manifest and
UI-source query variants across all search modes and repository scopes.
Rankings use indexed content, not assumed dependency names or filename
inclusion; no index rebuild is required. See
[How RAG Works](../technical/how-rag-works.md) and the
[project plan](plan.md) for existing behavior and index requirements.

## User experience

Add a **Search method** dropdown near the question input:

| Option | Intended use | Retrieval |
|---|---|---|
| **Semantic** | Concepts or questions without known identifiers | Existing vector search; default to preserve current behavior. |
| **Keyword** | Exact names, configuration keys or error text | Literal, case-insensitive matching against indexed source chunks, ranked by match relevance. |
| **Hybrid** | Questions benefiting from both approaches | Merge and rank semantic and keyword candidates. |
| **Iterative** | Questions where useful search terms emerge from evidence | Run bounded keyword searches, using the local model to propose and refine terms. |

Show brief help describing the trade-offs. Keep the chosen method when the app
reruns and identify it with the displayed answer so results are not mistaken
for those of a subsequently selected method. Keep the existing repository
selector, question, source cards, citation behavior and refresh controls.
Provide usable labels and status messages on desktop and mobile.

Show the active retrieval stage and elapsed time. For iterative search, show a
compact call/search count and stop reason, with the model-interpreted objective,
required evidence, distinctions, searched terms and assessed gaps in collapsed
Search details. Display model text literally
and label interpretation and sufficiency as assessments, not guarantees.
Retrieval time includes search-planning model calls; final answer generation
remains in the model-response phase.

## Retrieval contract

- Search only chunks from the existing valid, current index snapshot. All
  methods retain the current index-build and stale-index requirements, including
  the requirement that every repository be current for **All repositories**.
  Keyword and iterative modes therefore do not bypass initial indexing or
  embedding-model requirements. No new on-disk index is required initially.
- Use the same repository scope and scanner exclusions as the index. Do not
  read arbitrary paths selected by the model, follow symlinks, execute indexed
  code, or expose excluded files. Repository text and model-proposed terms are
  untrusted; treat terms as literal data, not commands, paths or regular
  expressions.
- Keep repository labels, paths and source line ranges intact. Return at most
  six source chunks to the existing grounded-answer pipeline.
  The cards must show the exact excerpts used for the evidence evaluation.
- For technology-stack questions, use generic query concepts for
  implementation language/runtime, declared dependencies and UI source. Rank
  only evidence from indexed text and vector relevance; do not assume concrete
  packages, include files by name, read arbitrary paths or rebuild the index.
- For **All repositories**, search all selected indexes and rank candidates
  globally, not six per repository. Use deterministic tie-breaking by repository
  identity, path and line range.
- Favor a missing documentation or code type only when the seventh-ranked
  candidate supplies it; replace the lowest-ranked selected chunk of the
  opposite type. Markdown is documentation; recognized programming and script
  extensions are code. Configuration and other types remain eligible. The
  preference is not a relevance check and does not guarantee a mix.
-   Keyword search extracts useful literal terms from the question, retains
  identifiers such as `OLLAMA_MODEL`, and ranks matches by term coverage and
  frequency. For technology-stack questions, generic dependency, runtime and
  UI-source terms supplement the question terms. Match indexed text, not
  filenames or model-generated paths. Bound query length, term count and
  candidate count.
- Hybrid search combines ranked semantic and keyword lists using reciprocal
  rank fusion rather than comparing incomparable raw scores. Deduplicate by
  repository identity and chunk location, and apply deterministic tie-breaking.
  An empty result from one branch is valid; operational failures are errors,
  not silent fallbacks.

## Iterative search

1. Prepare Hybrid and semantic candidates against the original question.
   The first planning call receives the unchanged question and up to five
   deduplicated Hybrid-then-semantic candidate excerpts. Ask the configured
   local model to interpret the question without assuming facts and assess
   those untrusted excerpts in the same structured response. This call is part
   of the existing three-call budget. Refinements use
   source excerpts and report evidence references, gaps, terms and a stop
   reason. Validate fields, limits and references against the exact prompt
   window. Retain the first objective, requirements, distinctions and previously
   referenced evidence across refinements;
   model support statements are assessments, not proof. A sufficiency
   assessment requires referenced evidence and an empty missing list;
   contradictions are explicit errors.
2. Search indexed chunk text for whole-term, case-insensitive matches. Do not
   interpret suggestions as paths, commands or regular expressions. Dotted
   identifiers such as `Three.js` are accepted as terms; path separators and
   regex syntax are rejected. Matching is within individual indexed chunks;
   a chunk edge can split an identifier and create an apparent whole-term match.
3. If the initial assessment is not sufficient, attempt the first literal
   search, including question anchors even without generated terms (including
   when the initial response says no progress). Use up to **three search
   rounds**, at most five terms per round (15 total),
   deduplicating terms and sources. Stop on model-assessed sufficiency or no
   progress, no matches or the round limit; different terms alone do not count
   as evidence progress. New anchor-only matches can reach assessment. The
   planner does not assess third-round results because the call budget is
   exhausted; the UI labels this and reports the stop reason. Suppress
   unsolicited repository-label terms unless the question mentions them.
   Up to 12 terms extracted from the full question can retrieve chunks on their
   own. Ranking prioritizes question coverage and uses BM25-style saturated
   frequency and rarity; generated terms can add candidates. Combine bounded
   lexical candidates with Hybrid bootstrap and original-question semantic
   candidates, and rerank against the full question using the existing
   embeddings. Defer overlapping chunks and repeated vendored-file chunks,
   while retaining deferred evidence to fill unused slots. Semantic reranking
   can still select lockfiles or vendored material. Build evidence options from
   up to six sources and select one ID. See
   [Iterative search](../technical/iterative-search.md) for details.

Terms are limited to 80 characters; each round checks all indexed chunks in the
selected scope and retains at most 20 literal matches for refinement. The scan
therefore remains global for **All repositories**, and CPU work scales with the
number of indexed chunks; three rounds and five terms per round cap the number
of passes. Before Hybrid bootstrap, Iterative rejects scopes over 10,000
chunks, 1,000 characters per chunk or 10 million total characters. Across
all rounds and final ranking it permits at most two million literal-match
attempts. A 120-second cooperative retrieval deadline starts before bootstrap
and is checked during scope validation and matching, and around bootstrap and
planning calls. It cannot interrupt an in-progress embedding, FAISS, or other
synchronous call; it reports the deadline after that call returns. Model
requests are bounded by the remaining retrieval time.
Exceeding a limit is an explicit error, never a partial-scope answer. These
limits do not apply to the other search modes. The final answer receives at
most six sources. Planning prompts
contain at most five excerpts, each capped at 1,000 characters, within a
12,000-character prompt limit, including JSON escaping; excerpts may be
shortened, but the original question is never truncated. If required planning
data cannot fit, fail explicitly.
Initial planning requests at most 2,048 generated tokens; subsequent
structured calls request at most 1,024. Planning responses are capped at 4,096
characters and the schema bounds each term. For models supporting boolean
thinking controls, initial planning enables thinking and later structured calls
disable it. Models without thinking are unchanged. Each model call has a
30-second network inactivity timeout; evidence evaluation is outside the
retrieval deadline and has a 300-second total limit. Report timeout,
unavailable model and invalid
structured output clearly. Do not silently substitute another method or claim
success. If valid searches find no sources, show the existing no-evidence
outcome. The model cannot invoke shell commands or arbitrary tools.

The submitted question is limited to 2,000 characters, and final local answer
generation is capped at 2,048 output tokens and 16,384 response characters;
Iterative evidence-evaluation calls each request at most 2,048 output tokens.
Semantic, Keyword and Hybrid request narrative answers with citations.
Iterative requests up to three claims with reference option IDs and exact
quotations (up to 400 characters per quote, 800 claim-text characters total),
or an empty claims array for insufficient information. Each quote must occur
in the corresponding source text, and each claim receives its own citations.
The evaluation receives the unchanged question and up to six ranked indexed
chunks, not the planning interpretation, search targets or gaps. Source paths,
line ranges and repository labels are included when available. The
metadata and chunks are untrusted; chunk context is not
necessarily complete. Prompts over 32,000 characters fail explicitly.
Candidates may be extended with adjacent, overlapping chunks from the same
indexed file. The total is bounded by four model calls: at most three planning
calls and one evidence evaluation. The application preserves original source numbers and the UI
presents supporting indexed text and matched quotations. Quotation matching
does not verify semantic support or relevance. Long lines or unavailable neighbors may remain incomplete, and
even complete lines can omit wider context.
Uncited narratives retain the citation warning; insufficient iterative results
are labeled as unverified. Malformed or invalid evaluation responses are errors.

This is bounded retrieval, not a general coding agent. A local model such as
`mimo-v2.6:9b` may choose poor terms or fail to follow the output format;
its effectiveness and latency must be measured, not assumed.
Lexical anchors can miss synonyms or later question terms; generated-term
matches without question words remain eligible. Neither embeddings nor these
heuristics guarantee implementation retrieval or supported answers.

## Verification and acceptance

- Existing semantic results and single- and multi-repository index behavior
  remain unchanged when **Semantic** is selected.
- Deterministic tests cover exact identifiers, no matches, ranking and
  deduplication, global multi-repository results, and semantic/keyword fusion.
- With a fake model, test multiple iterative rounds, each early-stop condition,
  the three-round cap, malformed responses, timeout/error reporting and resource
  limits. Verify bootstrap evidence, whole-term dotted identifiers, all 15
  possible refinement terms, lockfile relevance and that no untrusted term is
  interpreted as a command or regex.
- Verify stale or missing indexes, excluded content and symlinks cannot be
  bypassed by any mode. Check that returned citations and source cards refer
  only to the actual selected excerpts.
- Exercise the selector, progress, errors and answer attribution on desktop and
  mobile. Report any unverified configurations.
- Compare all four modes using the same repository revision, model and questions,
  including exact identifiers, conceptual questions and insufficient-evidence
  cases. The deterministic fixture and expected evidence are documented in
  [Manual evaluation](../evaluation.md). Record retrieved paths, citation
  support, errors, model calls and elapsed times using that procedure. Do not
  publish sensitive source text. Keep Semantic as the default until evidence
  supports a deliberate change.

## Out of scope

Agent-driven code edits, shell execution, arbitrary filesystem browsing, remote
search, changing the Ollama model, and replacing FAISS are not part of this
proposal.
