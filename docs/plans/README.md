# Plans and specifications

Grouped by topic and ordered by first date recorded in Git where known,
otherwise by creation or recording date. These dates do not necessarily
indicate when a feature was completed. See each document for implementation
and verification status.

## General plans and integrations

- **2026-12-13:** [Original project plan](plan.md) (historical)
- **2026-12-13:** [Incremental index refresh](incremental-indexing-spec.md) (implemented; benchmark pending)
- **2026-12-13:** [MCP integration](mcp-integration-spec.md) (implemented; validation complete for tested configurations)
- **2026-12-13:** [Answer-model selection](model-selection-spec.md) (implemented)
- **2026-12-13:** [Search modes and iterative retrieval](search-modes-spec.md) (implemented)
- **2026-12-15:** [MCP HTTP transport](mcp-http-transport-spec.md) (proposed)
- **2026-12-16:** [VS Code Ollama integration](vscode-ollama-integration-spec.md) (validated on Windows/Podman and with local VS Code chat)
- **2026-12-18:** [UI and RAG API separation](ui-api-separation-spec.md) (partially implemented; container runtime, browser, real-model and benchmark verification incomplete)
- **2026-12-25:** [Read-only Agent harness](agent-harness-spec.md) (unified context-driven Agent in Streamlit/API; repository-only Avalonia; real-model and visual verification gaps remain)
- **2026-12-23:** [Mode-specific example prompts](example-prompts-spec.md) (implemented in Streamlit; browser checked with a stubbed API)
- **2026-12-24:** [VS Code agent client](vscode-agent-integration-spec.md) (proposed; depends on shared harness contracts)

## Frontends

- **2026-12-20:** [Streamlit behavior baseline](frontends/streamlit-behavior-baseline.md) (current-behavior reference)
- **2026-12-20:** [.NET Avalonia desktop frontend](frontends/dotnet-avalonia-desktop-spec.md) (partially implemented; deployed locally with Podman)
