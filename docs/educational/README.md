# Educational guides

These guides use this repository assistant as a hands-on example for learning
Python, C#, frontend frameworks, retrieval-augmented generation (RAG), MCP
retrieval, agent harnesses, local model deployment and application architecture.
They explain concepts and point to the implementation;
the [technical documentation](../technical/README.md) remains the detailed
implementation reference. Check the linked code and specifications for current
behavior because implementation details can change.

## Learning paths

Follow each path in order, or select a topic that interests you.

### Architecture

1. [Application architecture and data flow](architecture/application-architecture.md)
2. [Infrastructure architecture](architecture/infrastructure-architecture.md)
3. [Agent harnesses: bounded model decisions](architecture/agent-harness.md)

### Modern AI development

1. [Modern AI development types](modern-ai-development/modern-ai-development-types.md)

### Python and Streamlit

1. [Python fundamentals](languages/python/python-fundamentals.md)
2. [Python and the application structure](languages/python/getting-started.md)
3. [Streamlit framework](frontends/streamlit/streamlit-framework.md)
4. [Python libraries and testing](languages/python/testing-and-libraries.md)

### C# and Avalonia

1. [C# fundamentals](languages/csharp/csharp-fundamentals.md)
2. [Avalonia desktop frontend](frontends/avalonia/avalonia-framework.md)
3. [Application architecture and data flow](architecture/application-architecture.md)

The Avalonia frontend is partially implemented. Its learning path explains
current code and identifies deployment and verification limits; it is not a
claim of feature parity with Streamlit.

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
project code or configuration, and provide review questions with answers
hidden in collapsible disclosures in each guide. The answers are indented
within their disclosures to distinguish them from the questions. Mermaid
diagrams share a high-contrast slate-and-blue style, with accessible titles
and descriptions so their meaning does not depend on color alone. Edge labels
retain Mermaid's renderer-native styling rather than a fixed text color.
Simplified examples are labeled; follow the links to technical documentation
for full contracts and operational details. Selective further reading links to
external maintainers' documentation, which may describe newer versions.

Language guides live under `languages/` and framework-specific guides under
`frontends/`. Learning paths can combine both with shared architecture, RAG and
deployment topics without duplicating them. Add another language or frontend
there when a guide needs it.

The shared core, API and MCP adapter are Python. Streamlit provides a browser
interface; the partial Avalonia frontend is a C# desktop application. The
presentation has a separate TypeScript build and JavaScript runtime; it is not
required for the application learning paths.

## Scope and trust

Examples are educational, not a substitute for the current technical contract,
security review or operational guide. Repository text and retrieved excerpts
are untrusted input. Never execute example-repository code just to follow a
guide, expose the unauthenticated UI to untrusted networks, or send source
content to a model without checking the provider and data-handling implications.
Model answers and citations require human verification.
