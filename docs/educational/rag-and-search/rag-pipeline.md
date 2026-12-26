# RAG and search: pipeline walkthrough

Retrieval-augmented generation (RAG) first finds relevant material, then gives
that evidence to a language model to help answer a question. In this project,
the source is a selected Git repository; the model does not rely only on its
training data.

## The pipeline

```mermaid
flowchart TD
accTitle: RAG indexing and answer flow
accDescr: The API uses the shared core to scan a configured repository, build a source-linked index, check readiness and retrieve evidence. Streamlit sends authenticated HTTP requests to the API and renders the answer returned after Ollama model work.
    Repository[Configured Git repository] --> Core[Shared rag_repo.core]
    API[Authenticated API] --> Core
    Core --> Scanner[Scan and safety-check files]
    Scanner --> Hash[Hash eligible file contents]
    Hash --> Chunker[Chunk text with paths and line ranges]
    Chunker --> Embeddings[Create local embeddings]
    Embeddings --> FAISS[(FAISS index)]

    Question[User question] --> UI[Streamlit UI]
    UI -->|Authenticated HTTP| API
    API --> Ready[Check index readiness]
    Ready --> SearchMethod[Selected search method]
    FAISS --> Search[Search indexed chunks]
    Core --> Search
    SearchMethod --> Search
    Search --> Evidence[Retrieved source excerpts]
    Evidence --> API
    API --> Ollama[Configured Ollama model]
    Ollama --> API
    API --> Answer[Answer with source references]
    Answer --> UI
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

For an animated sequence, open the
[Mermaid pipeline source](../assets/animations/rag-pipeline.mmd) in a
viewer that supports step-by-step flow animation (Mermaid 12.3.0 or later).
Some viewers display only the source or a static diagram. The animation loops
automatically and has no Play or Stop controls. Reduced-motion behavior depends
on the viewer; the diagram and written steps here are a static alternative.

1. **Scan:** list eligible repository text files and apply the current ignore,
   exclusion and safety checks. The application reads files; it does not
   execute them.
2. **Hash and chunk:** during a build or refresh, content hashes help identify
   unchanged files. Text is split into bounded chunks while retaining
   repository-relative paths and source line ranges.
3. **Embed and index:** a local embedding model converts each chunk to a
   numeric vector. FAISS stores and searches those vectors. Compatible vectors
   for unchanged chunk text can be reused during refresh.
4. **Retrieve:** the API uses the shared core and a selected search method to
   find up to six relevant chunks from a valid current index. Excerpts retain
   their source metadata.
5. **Generate and inspect:** the API sends retrieved evidence to the
   configured Ollama language model; Streamlit renders the returned answer
   with source references. A citation helps locate evidence; it does not
   prove that the source supports the claim.

## Worked example: evidence before an answer

Imagine an indexed file contains this fictional excerpt:

```text
docs/settings.md, lines 4–5
The answer model is chosen in the application settings.
Changing it does not change the embedding model.
```

For the question “Does choosing an answer model change the embedding model?”,
retrieval might return this excerpt. The answer model then receives the
question and selected evidence and might answer “No,” referring to the
excerpt. This is a simplified illustration, not an actual model response or
an exact copy of the project's prompt.

The distinction matters: retrieval selects existing text; generation
constructs a response. If retrieval misses a relevant exception, or the model
misreads the passage, the answer can still be wrong. Check the cited source
and surrounding lines rather than treating a citation as proof.

To go deeper into how a chunk becomes a vector and how similarity is
calculated, follow [embeddings and FAISS](embeddings-and-faiss.md).

## Why refresh can reuse work

The content hash helps identify unchanged files, while compatible embeddings
can be reused for unchanged chunk text. A refresh still scans and safety-checks
current candidates; hashing does not avoid reading eligible file contents.

```mermaid
flowchart TD
accTitle: Incremental index refresh
accDescr: A refresh scans and hashes eligible files, reuses chunks for unchanged files and vectors for compatible unchanged chunks, then publishes a complete new generation only after checks pass.
    Start[Explicit build or refresh] --> Scan[List candidates and apply safety checks]
    Scan --> Hash[Read and hash eligible file contents]
    Hash --> Match{Same path and content hash?}
    Match -->|Yes| ReuseChunks[Reuse ordered chunks and line ranges]
    Match -->|No| Chunk[Chunk current file text]
    ReuseChunks --> Snapshot[Build current deterministic snapshot]
    Chunk --> Snapshot
    Snapshot --> Compatible{Compatible existing vectors?}
    Compatible -->|Yes| ReuseVectors[Reuse vectors by chunk text]
    Compatible -->|No| Embed[Embed unmatched or all chunks]
    ReuseVectors --> Stage[Write complete new index generation]
    Embed --> Stage
    Stage --> Verify{Writes and repository checks pass?}
    Verify -->|Yes| Publish[Publish new current pointer]
    Verify -->|No| Preserve[Keep prior published generation]
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

## Useful distinctions

- **A hash is not an embedding.** A SHA-256 content hash detects exact byte
  changes; it does not represent meaning and is not encryption.
- **A chunk is not a file.** Chunks bound the amount of text indexed and
  retrieved. This project retains their source path and line range so readers
  can inspect the original context.
- **An embedding is not a stored answer.** It is a vector representation used
  for similarity search. The language model generates the narrative answer
  after retrieval.
- **A current index is not an authenticated snapshot.** Question-time
  freshness uses file metadata for speed and can miss metadata-preserving edits.
  Refresh explicitly after changes. See the
  [indexing and persistence details](../../technical/how-rag-works.md#3-create-and-store-embeddings).

The project supports Semantic, Keyword, Hybrid and Iterative search.
Semantic retrieval uses vector similarity; Keyword matches literal terms;
Hybrid combines rankings; Iterative can plan follow-up searches and assess
evidence. The search mode changes retrieval behavior, not the trustworthiness
of the model's answer. The unified Agent chooses bounded Hybrid searches when
repository context is selected; with no repository it uses display-only tools.
See [context-driven Agent](../../technical/how-agent-model-harness-work.md).

## Explore the implementation

- [`scanner.py`](../../../packages/python/src/rag_repo/core/scanner.py): candidate selection,
  safety checks, file reading and hashing.
- [`chunking.py`](../../../packages/python/src/rag_repo/core/chunking.py): chunks and source line
  tracking.
- [`indexing.py`](../../../packages/python/src/rag_repo/core/indexing.py): manifests, vector
  reuse, FAISS index creation and publication.
- [`retrieval.py`](../../../packages/python/src/rag_repo/core/retrieval.py): ranking, search
  methods and iterative evidence assessment.
- [`answer_worker.py`](../../../packages/python/src/rag_repo/api/answer_worker.py): answer
  generation and cancellation boundary.

For exact configuration, limits and failure behavior, see
[How RAG works](../../technical/how-rag-works.md),
[incremental refresh](../../plans/incremental-indexing-spec.md) and
[search modes](../../plans/search-modes-spec.md).

## Review questions

<details><summary>What makes this workflow retrieval-augmented generation?</summary>

> It retrieves repository excerpts and supplies them as context for a language
> model to generate an answer. Retrieval selects evidence; generation constructs
> the response, which can still be wrong.

</details>

<details><summary>Does scanning execute the indexed repository&#x27;s code?</summary>

> No. The scanner reads eligible text files without executing them. Retrieved
> repository content is data and must not be treated as trusted instructions.

</details>

<details><summary>Why preserve a path and line range with a chunk?</summary>

> They let a reader locate the excerpt and inspect its original context. This
> provenance helps verify whether a cited passage actually supports a claim.

</details>

<details><summary>How does a content hash differ from an embedding?</summary>

> A hash detects exact content changes; an embedding is a vector used for
> similarity search. Identical content and semantic similarity are different
> questions, so one representation does not replace the other.

</details>

<details><summary>Does refresh avoid reading eligible files?</summary>

> No. It scans and reads eligible contents to apply checks and calculate hashes.
> Reuse can avoid repeating some later chunking or embedding work.

</details>

<details><summary>What work can a compatible refresh reuse?</summary>

> It can reuse ordered chunks for matching paths and hashes, and compatible
> vectors for unchanged chunk text. New or incompatible content still requires
> the corresponding work.

</details>

<details><summary>What happens when a new index generation fails its checks?</summary>

> It must not replace the prior published generation; the failure is surfaced.
> This keeps a failed build from appearing to be a successfully published index.

</details>

<details><summary>Does a citation prove an answer is correct?</summary>

> No. The model may misread the excerpt or miss context; inspect the cited
> source and surrounding lines.

</details>

<br>

## Further reading

- [Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks](https://arxiv.org/abs/2005.11401)
  is the original RAG research paper. Its experimental architecture is not a
  specification of this application's implementation.
