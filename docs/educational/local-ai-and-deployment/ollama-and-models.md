# Ollama and local models

This project uses two model roles. A local **embedding model** creates vectors
for retrieval; the **answer model** generates language from a question and
retrieved excerpts. Ollama serves the answer model for the Streamlit
workflow. See [embeddings and FAISS](../rag-and-search/embeddings-and-faiss.md)
for the other role.

```mermaid
flowchart TD
accTitle: Embedding and answer model roles
accDescr: Indexed excerpts are embedded for retrieval. A semantic question is also embedded to select excerpts, which are supplied with the question to the answer model.
    Excerpts[Indexed excerpts] --> Embed[Embedding model]
    Embed --> Index[Vector index]
    Question[Question] --> QueryEmbed[Embedding model]
    QueryEmbed --> Search[Semantic retrieval]
    Index --> Search
    Search --> Evidence[Selected excerpts]
    Evidence --> AnswerModel[Ollama answer model]
    Question --> AnswerModel
    AnswerModel --> Answer[Answer and source references]
```

This simplified diagram shows semantic retrieval; other search modes can
select evidence differently.

## From evidence to an answer

After a valid index is searched, selected excerpts and the question become
input to the configured answer model. The answer and source references are
displayed for inspection. A model can misunderstand evidence, invent a claim
or cite a source that does not support it; check the cited lines yourself.

The configured answer models are selected through the application settings and
UI. The app can check readiness and explicitly request a model load. Loading
is not downloading and does not guarantee GPU allocation. Initial model setup
may require network access and enough disk space; inference can run locally
once the needed assets are available.

### Worked example: two model jobs

Suppose a fictional repository contains “The service uses port 9000,” and a
user asks “Which port does the service use?”

1. The embedding model turns the indexed excerpt and the question into
   vectors. Retrieval uses their similarity to help select evidence.
2. The selected excerpt and question are supplied to the answer model.
3. The answer model might respond “Port 9000” with a source reference. The
   reader checks that the cited text and surrounding configuration actually
   support that claim.

The value `9000` is invented for this exercise. Similar vectors and a fluent
answer do not verify that a configuration is current or that the model
reasoned correctly. The [embeddings guide](../rag-and-search/embeddings-and-faiss.md)
shows a numerical example.

## Local model does not mean every client is local

The base Compose configuration lets the app contact Ollama on its service
network without publishing Ollama to the host. A separate opt-in exposes
Ollama on loopback for VS Code. Selecting that provider for chat does not
automatically connect chat to the repository index.

The optional MCP server returns excerpts, not generated answers, and has no
network path to Ollama in the Compose configuration. An MCP client may choose
a remote model and transmit excerpts to it. Verify the provider and data
handling of each client if local-only processing is important.

## Review questions

Select a chevron to reveal the answer.

<div>
<strong>1. What is the embedding model&#x27;s job?</strong>
<details><summary aria-label="Show answer to question 1: What is the embedding model&#x27;s job?" title="Show answer to question 1: What is the embedding model&#x27;s job?">&#8203;</summary>

It maps text to vectors used for similarity-based retrieval.

</details>
</div>

<div>
<strong>2. What is the answer model&#x27;s job?</strong>
<details><summary aria-label="Show answer to question 2: What is the answer model&#x27;s job?" title="Show answer to question 2: What is the answer model&#x27;s job?">&#8203;</summary>

It generates language from the question and selected evidence.

</details>
</div>

<div>
<strong>3. Is Ollama the project&#x27;s FAISS index?</strong>
<details><summary aria-label="Show answer to question 3: Is Ollama the project&#x27;s FAISS index?" title="Show answer to question 3: Is Ollama the project&#x27;s FAISS index?">&#8203;</summary>

No. The API uses Ollama for answer generation; FAISS stores and searches
retrieval vectors.

</details>
</div>

<div>
<strong>4. Does loading a model mean it was downloaded or placed on a GPU?</strong>
<details><summary aria-label="Show answer to question 4: Does loading a model mean it was downloaded or placed on a GPU?" title="Show answer to question 4: Does loading a model mean it was downloaded or placed on a GPU?">&#8203;</summary>

No. Loading is distinct from downloading and does not guarantee GPU allocation.

</details>
</div>

<div>
<strong>5. What could go wrong in the fictional port example?</strong>
<details><summary aria-label="Show answer to question 5: What could go wrong in the fictional port example?" title="Show answer to question 5: What could go wrong in the fictional port example?">&#8203;</summary>

The excerpt might be outdated or incomplete, or the model might misread it;
inspect the source and surrounding configuration.

</details>
</div>

<div>
<strong>6. How does the app reach Ollama in the base Compose setup?</strong>
<details><summary aria-label="Show answer to question 6: How does the app reach Ollama in the base Compose setup?" title="Show answer to question 6: How does the app reach Ollama in the base Compose setup?">&#8203;</summary>

Through the Ollama service name on the Compose network, without a base host
port mapping.

</details>
</div>

<div>
<strong>7. Does an Ollama connection automatically make VS Code chat RAG-aware?</strong>
<details><summary aria-label="Show answer to question 7: Does an Ollama connection automatically make VS Code chat RAG-aware?" title="Show answer to question 7: Does an Ollama connection automatically make VS Code chat RAG-aware?">&#8203;</summary>

No. Model inference and repository retrieval are separate integrations.

</details>
</div>

<div>
<strong>8. Can an MCP client forward excerpts to a remote model?</strong>
<details><summary aria-label="Show answer to question 8: Can an MCP client forward excerpts to a remote model?" title="Show answer to question 8: Can an MCP client forward excerpts to a remote model?">&#8203;</summary>

Yes. Verify the client's provider and data handling if local-only processing
is required.

</details>
</div>

<br>

For setup and host-specific limitations, use the
[deployment guide](../../deployment.md) and
[VS Code guide](../../how-to-guide/vscode-ollama.md).

## Further reading

- [Ollama quickstart](https://docs.ollama.com/quickstart) explains basic model
  service use. Model availability and project configuration may differ.
