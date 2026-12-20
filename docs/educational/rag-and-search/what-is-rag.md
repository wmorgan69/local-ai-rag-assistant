# What is RAG?

Retrieval-augmented generation (RAG) is a way to help a language model answer
with information found outside the model. Instead of asking the model to rely
only on patterns learned during training, a system first **retrieves** relevant
material and then supplies it as context for **generation**.

RAG is useful when the answer depends on documents that change, are specific
to an organization, or were not part of a model's training. Retrieval can
provide evidence, but it does not guarantee a correct or current answer.

## The idea in four steps

```mermaid
flowchart TD
accTitle: Retrieval-augmented generation
accDescr: A question is used to retrieve relevant source passages. The question and selected passages are given to a language model, which generates an answer for a person to check against the sources.
    Question[Question] --> Retrieve[Retrieve relevant passages]
    Sources[Source collection] --> Retrieve
    Retrieve --> Evidence[Selected evidence]
    Evidence --> Generate[Language model generates an answer]
    Question --> Generate
    Generate --> Check[Person checks the answer and sources]
```

1. A person asks a question.
2. A retrieval system selects potentially relevant passages from a source
   collection. Different systems can use keyword, vector or other search.
3. A language model receives the question and selected passages, then
   generates an answer.
4. The reader checks whether the evidence is relevant, current and supports
   the answer.

The diagram is conceptual. Systems differ in how they index, retrieve, cite
and generate; a RAG system does not have to use a particular model or vector
database.

## A small example

Imagine a fictional team guide says: “The test server uses port 9000.” Someone
asks, “Which port does the test server use?” A RAG system might retrieve that
passage and give it to the model alongside the question. The model might answer
“Port 9000” and provide a source reference.

The number and passage are invented for learning. If retrieval selects an old
guide, misses a newer configuration, or the model misreads the text, the
answer can still be wrong. Check the original source and its context.

## How this project uses the idea

This assistant scans eligible text files in a configured Git repository without
executing them, splits text into source-linked chunks and builds an index. The
Streamlit UI sends questions to the authenticated API; the API retrieves
excerpts from a current index and can pass them to an Ollama answer model.
Paths and line ranges help a person inspect the evidence; they are not proof
that a claim is supported.

The optional MCP server is a separate retrieval interface: it returns excerpts
to a client and does not generate an answer. The
[pipeline walkthrough](rag-pipeline.md) explains the project's indexing,
search and freshness behavior in detail.

## Review questions

Select a chevron to reveal the answer.

<div>
<strong>1. What do the initials RAG stand for?</strong>
<details><summary aria-label="Show answer to question 1: What do the initials RAG stand for?" title="Show answer to question 1: What do the initials RAG stand for?">&#8203;</summary>

Retrieval-augmented generation.

</details>
</div>

<div>
<strong>2. What happens before the model generates an answer?</strong>
<details><summary aria-label="Show answer to question 2: What happens before the model generates an answer?" title="Show answer to question 2: What happens before the model generates an answer?">&#8203;</summary>

The system retrieves potentially relevant source passages and provides
selected evidence with the question.

</details>
</div>

<div>
<strong>3. Why might RAG help with a team's changing documentation?</strong>
<details><summary aria-label="Show answer to question 3: Why might RAG help with a team's changing documentation?" title="Show answer to question 3: Why might RAG help with a team's changing documentation?">&#8203;</summary>

It can retrieve material outside the model's training, although the available
index and selected passages must still be checked for freshness and relevance.

</details>
</div>

<div>
<strong>4. Must every RAG system use a vector database?</strong>
<details><summary aria-label="Show answer to question 4: Must every RAG system use a vector database?" title="Show answer to question 4: Must every RAG system use a vector database?">&#8203;</summary>

No. Retrieval can use different approaches, including keyword search or
vector similarity.

</details>
</div>

<div>
<strong>5. What can go wrong if retrieval misses an important passage?</strong>
<details><summary aria-label="Show answer to question 5: What can go wrong if retrieval misses an important passage?" title="Show answer to question 5: What can go wrong if retrieval misses an important passage?">&#8203;</summary>

The model may answer without needed context or miss an exception, even if the
answer sounds confident.

</details>
</div>

<div>
<strong>6. Does a citation guarantee that a claim is true?</strong>
<details><summary aria-label="Show answer to question 6: Does a citation guarantee that a claim is true?" title="Show answer to question 6: Does a citation guarantee that a claim is true?">&#8203;</summary>

No. Check the cited passage, surrounding context and whether the source is
current and supports the claim.

</details>
</div>

<div>
<strong>7. What sources does this assistant index?</strong>
<details><summary aria-label="Show answer to question 7: What sources does this assistant index?" title="Show answer to question 7: What sources does this assistant index?">&#8203;</summary>

Eligible text files from configured Git repositories, subject to the
project's scanning and safety rules.

</details>
</div>

<div>
<strong>8. Does this project's MCP server generate the answer?</strong>
<details><summary aria-label="Show answer to question 8: Does this project's MCP server generate the answer?" title="Show answer to question 8: Does this project's MCP server generate the answer?">&#8203;</summary>

No. It returns retrieval results; the client decides whether to use a model.

</details>
</div>

<br>

Continue with the [RAG pipeline walkthrough](rag-pipeline.md).

## Further reading

- [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401)
  is the original research paper; its architecture is not this project's
  implementation specification.
