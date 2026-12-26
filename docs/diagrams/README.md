# Shared diagrams

Diagrams are grouped by subject. Each diagram and its surrounding documentation
describe whether it represents implemented behavior, a proposal or a
partially verified deployment.

- [Architecture](architecture/): application and Compose topology.
- Agents:
  - [Application harnesses](agents/application/): the assistant's agent flows.
    - [Agent harness overview](agents/application/agent-harness-overview.svg)
    - [Repository-free Agent](agents/application/agent-harness-repository-free-answer-flow.svg)
    - [Repository-scoped Agent](agents/application/agent-harness-scoped-answer-flow.svg)
    - [Repository search detail](agents/application/agent-harness-repository-search-answer-flow.svg)
    - [Shared context and result data flow](agents/application/agent-harness-context-result-flow.svg)
  - [Development workflows](agents/development/): development, testing and
    review workflows.
- [Integrations](integrations/): MCP retrieval and VS Code Ollama access.
- [Proposals](proposals/): diagrams of proposed designs.

Application harness diagrams highlight one illustrative path once. The complete
static flow remains visible, including when reduced motion is requested.

The presentation build copies selected diagrams into its output under stable
filenames; see the [presentation guide](../technical/presentation.md).
