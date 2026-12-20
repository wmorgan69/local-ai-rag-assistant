# Educational guides

These guides use this repository assistant as a hands-on example for learning
Python and Streamlit, retrieval-augmented generation (RAG), MCP retrieval,
local model deployment and application architecture. They explain concepts and
point to the implementation;
the [technical documentation](../technical/README.md) remains the detailed
implementation reference. Check the linked code and specifications for current
behavior because implementation details can change.

## Learning paths

Follow each path in order, or select a topic that interests you.

### Architecture

1. [Application architecture and data flow](architecture/application-architecture.md)
2. [Infrastructure architecture](architecture/infrastructure-architecture.md)

### Python and Streamlit

1. [Python fundamentals](python-and-streamlit/python-fundamentals.md)
2. [Python and the application structure](python-and-streamlit/getting-started.md)
3. [Streamlit framework](python-and-streamlit/streamlit-framework.md)
4. [Libraries and testing](python-and-streamlit/testing-and-libraries.md)

### RAG and search

1. [What is RAG?](rag-and-search/what-is-rag.md)
2. [RAG pipeline and indexing walkthrough](rag-and-search/rag-pipeline.md)
3. [Embeddings and FAISS](rag-and-search/embeddings-and-faiss.md)
4. [Search strategies](rag-and-search/search-strategies.md)

### MCP

1. [What is MCP?](mcp/what-is-mcp.md)
2. [Read-only retrieval](mcp/read-only-retrieval.md)
3. [Tools and trust boundaries](mcp/tools-and-trust.md)

### Local AI and deployment

1. [Ollama, Docker Compose and VS Code](local-ai-and-deployment/local-setup.md)
2. [Ollama and models](local-ai-and-deployment/ollama-and-models.md)
3. [Docker Compose](local-ai-and-deployment/docker-compose.md)

Deep dives introduce fundamentals through small examples, connect them to
project code or configuration, and provide review questions with answer
checks in each guide.
Simplified examples are labeled; follow the links to technical documentation
for full contracts and operational details. Selective further reading links to
external maintainers' documentation, which may describe newer versions.

The core application and adapters are Python. Streamlit provides the browser
interface. The presentation has a separate TypeScript build and JavaScript
runtime; it is not required for the application learning paths.

## Scope and trust

Examples are educational, not a substitute for the current technical contract,
security review or operational guide. Repository text and retrieved excerpts
are untrusted input. Never execute example-repository code just to follow a
guide, expose the unauthenticated UI to untrusted networks, or send source
content to a model without checking the provider and data-handling implications.
Model answers and citations require human verification.
