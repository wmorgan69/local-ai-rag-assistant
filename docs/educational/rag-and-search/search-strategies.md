# Search strategies: semantic, keyword, hybrid and iterative

The application offers different ways to select evidence from a current
repository index. The best method depends on the question; no mode guarantees
that a result is relevant or that a model's answer is correct.

| Method | Useful when | Main trade-off |
|---|---|---|
| Semantic | You know the concept but not the exact words | Similarity can miss or mis-rank specific identifiers. |
| Keyword | You have a setting name or other literal term | Different wording can be missed. |
| Hybrid | Both meaning and literal matches may help | Combining rankings does not prove relevance. |
| Iterative | Evidence suggests follow-up terms are needed | Additional model calls take time and their assessments can be wrong. |

**Agent (experimental)** is a separate context-driven answer mode, not another
ranking algorithm. With one or All repositories it can choose bounded Hybrid
searches and inspect returned sources; without a repository it uses
display-only actions and does not retrieve evidence. See the
[Agent harness guide](../architecture/agent-harness.md).

Keyword ranking considers term coverage and frequency within indexed text.
Hybrid uses **reciprocal rank fusion** (RRF): it combines positions in ranked
lists rather than treating keyword and vector scores as comparable.

## A question and two possible excerpts

Suppose the question asks “Where is `OLLAMA_MODEL` configured?” One fictional
excerpt contains that exact identifier; another says “choose the answer
model” without naming it. Keyword search can favor the literal match.
Semantic search may associate the second passage with the meaning of the
question, even without the exact identifier.

Neither outcome is guaranteed: token selection, candidate limits, vector
similarity and other ranking rules matter. Both methods return evidence, not
a verified answer. Hybrid combines their ranked candidates as illustrated
below.

```mermaid
flowchart TD
accTitle: Hybrid search combines rankings
accDescr: A question is sent to semantic and keyword ranking. Reciprocal rank fusion combines their candidate rankings before bounded source selection.
    Question[Question] --> Semantic[Semantic ranking]
    Question --> Keyword[Keyword ranking]
    Semantic --> Fusion[Reciprocal rank fusion]
    Keyword --> Fusion
    Fusion --> Sources[Bounded source selection]
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

The diagram is a conceptual view of Hybrid. Iterative starts with Hybrid and
semantic candidates, then may refine the search with generated keyword terms
before semantic reranking.

## A worked RRF example

For a simplified example, use the project's default constant `60`. Each list
contributes `1 / (60 + rank)` to an excerpt's score; a missing excerpt
contributes nothing for that list.

| Excerpt | Semantic rank | Keyword rank | Combined score, approximately |
|---|---:|---:|---:|
| A | 1 | 2 | 0.03252 |
| B | 2 | 1 | 0.03252 |
| C | 3 | not listed | 0.01587 |

A and B tie in this simplified example; deterministic source identity is used
to break ties. Actual selection also applies result bounds and source-mix
behavior, so a toy ranking does not predict every displayed source.

Iterative search starts with Hybrid and semantic candidates. It uses bounded
model-assisted planning and can search indexed text using generated terms,
then semantically reranks the candidate union. Suggested terms are data, not
shell commands or paths. The model's assessment that evidence is sufficient
is an assessment, not a verification. MCP exposes semantic, keyword and
hybrid search; it does not expose the Streamlit iterative mode. See the
[Iterative retrieval flow](../../technical/iterative-search.md#retrieval-flow)
for the full sequence.

## Review questions

<details><summary>Which mode is a reasonable first try for a known literal setting?</summary>

> Keyword search can match the exact identifier, such as `OLLAMA_MODEL`.
> This is useful when spelling matters, though the retrieved context still needs
> to be checked.

</details>

<details><summary>Why might semantic search find a differently worded explanation?</summary>

> Vector similarity can associate related meanings without an exact term match;
> the ranking is not guaranteed.

</details>

<details><summary>What does Hybrid combine?</summary>

> Semantic and keyword candidate rankings, using reciprocal rank fusion. This
> allows results favored by either approach to contribute to the combined ranking.

</details>

<details><summary>Why combine ranks instead of directly adding raw scores?</summary>

> The keyword and vector scores are not treated as directly comparable; RRF
> uses positions in each list. A result appearing high in multiple lists can
> receive contributions from each of them.

</details>

<details><summary>What score does C receive in the toy RRF example?</summary>

> Approximately `0.01587`, from `1 / (60 + 3)`.

</details>

<details><summary>Why do A and B tie in that example?</summary>

> Each has one first-place and one second-place contribution; source identity
> provides deterministic tie-breaking. The tie is about the rank contributions,
> not proof that the two excerpts are equally useful.

</details>

<details><summary>What can Iterative search do after its initial candidates?</summary>

> It can use bounded model-assisted planning and keyword refinement, then
> semantically rerank the candidate union. The process has explicit bounds and
> does not guarantee that all relevant evidence will be found.

</details>

<details><summary>Does MCP expose the Streamlit Iterative search mode?</summary>

> No. Its supported methods are semantic, keyword and hybrid. Iterative is a
> separate application search mode rather than an MCP tool option.

</details>

<br>

## Further reading

- [Sentence Transformers: semantic textual similarity](https://sbert.net/docs/sentence_transformer/usage/semantic_textual_similarity.html)
  gives background on comparing text embeddings. Hybrid and Iterative behavior
  in this project is described by the linked search specification.
