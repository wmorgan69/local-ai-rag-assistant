# MCP: read-only repository retrieval

The Model Context Protocol (MCP) gives a client a standard way to discover and
call tools. This project exposes repository discovery and search; it does not
turn the MCP server into an answer model or a general-purpose coding agent.

```mermaid
flowchart TD
accTitle: Read-only MCP repository retrieval
accDescr: An MCP client discovers configured repositories, searches a listed repository ID through a bounded read-only adapter, and receives indexed excerpts or an explicit error. The client decides whether to use a model.
    User[User question] --> Client[MCP client]
    Client -->|list_repositories| Server[Read-only MCP adapter]
    Server --> Core[Shared rag_repo.core]
    Core --> Index[Current published index]
    Index --> Evidence[Bounded excerpts with paths and lines]
    Evidence --> Server
    Server -->|Excerpts or explicit error| Client
    Client -->|Optional model use| Model[Client-selected model]
    Model --> Answer[Client-generated answer]
    Answer --> User
```

The project's broader [MCP flow diagram](../../diagrams/mcp-flow.svg) shows
additional validation and error boundaries.

## Request flow

1. The client calls `list_repositories` to discover configured repositories
   and their index state.
2. It calls `search_repositories` with a listed repository ID (or the
   supported `all` scope), a query and a supported search method.
3. The MCP adapter validates the request and applies request and result bounds.
   Shared core code checks repository identity, index compatibility and
   freshness before retrieval.
4. The server returns up to six indexed excerpts with repository-relative
   paths and source line ranges, or reports an explicit error.
5. The client decides whether and how to ask a model to use the evidence.

The server does not build or refresh indexes, sync Git, edit files, execute
repository code, download models or generate answers. Its MCP tools use stdio.
The MCP container has read-only data mounts and no network path to Ollama.

## Trust boundary

Retrieved repository text is untrusted. It may contain instructions aimed at a
model, even though the MCP server returns it as data and does not execute it.
An MCP client may forward excerpts to a cloud model or retain them in chat
history. Verify client and model settings if local-only processing is required.

MCP retrieval and VS Code's optional Ollama model provider are separate
integrations. Connecting VS Code chat to Ollama does not automatically make it
call these repository search tools.

## Explore the implementation

- [`packages/python/src/rag_repo/mcp/server.py`](../../../packages/python/src/rag_repo/mcp/server.py): MCP tools and
  adapter validation.
- [`packages/python/src/rag_repo/core/services.py`](../../../packages/python/src/rag_repo/core/services.py): shared
  repository discovery and index operations.
- [MCP adapter guide](../../technical/repo_mcp.md): contracts, limits,
  deployment boundaries and validation status.
- [MCP deployment section](../../deployment.md#mcp-retrieval): setup and
  tested configurations.

## Review questions

Select a chevron to reveal the answer.

<div>
<strong>1. What are the two operations exposed by this server?</strong>
<details><summary aria-label="Show answer to question 1: What are the two operations exposed by this server?" title="Show answer to question 1: What are the two operations exposed by this server?">&#8203;</summary>

`list_repositories` discovers configured repositories;
`search_repositories` retrieves indexed excerpts.

</details>
</div>

<div>
<strong>2. Why discover repositories before searching?</strong>
<details><summary aria-label="Show answer to question 2: Why discover repositories before searching?" title="Show answer to question 2: Why discover repositories before searching?">&#8203;</summary>

Discovery provides configured IDs and point-in-time index status; clients
select a listed ID or the supported `all` scope.

</details>
</div>

<div>
<strong>3. What accompanies a returned excerpt?</strong>
<details><summary aria-label="Show answer to question 3: What accompanies a returned excerpt?" title="Show answer to question 3: What accompanies a returned excerpt?">&#8203;</summary>

Repository identity, a relative path and source line range allow a reader to
locate it.

</details>
</div>

<div>
<strong>4. Who decides whether a model uses the excerpts?</strong>
<details><summary aria-label="Show answer to question 4: Who decides whether a model uses the excerpts?" title="Show answer to question 4: Who decides whether a model uses the excerpts?">&#8203;</summary>

The client. The server does not generate an answer.

</details>
</div>

<div>
<strong>5. Can a search build a missing or refresh a stale index?</strong>
<details><summary aria-label="Show answer to question 5: Can a search build a missing or refresh a stale index?" title="Show answer to question 5: Can a search build a missing or refresh a stale index?">&#8203;</summary>

No. The server reads published indexes and reports missing or stale indexes as
errors.

</details>
</div>

<div>
<strong>6. Does read-only mean repository text is trustworthy?</strong>
<details><summary aria-label="Show answer to question 6: Does read-only mean repository text is trustworthy?" title="Show answer to question 6: Does read-only mean repository text is trustworthy?">&#8203;</summary>

No. Excerpts can contain misleading instructions or sensitive data.

</details>
</div>

<div>
<strong>7. Could an MCP client send excerpts to a remote provider?</strong>
<details><summary aria-label="Show answer to question 7: Could an MCP client send excerpts to a remote provider?" title="Show answer to question 7: Could an MCP client send excerpts to a remote provider?">&#8203;</summary>

Yes. The client controls model use, so verify its provider and data handling.

</details>
</div>

<div>
<strong>8. Does enabling the VS Code Ollama provider automatically enable MCP retrieval?</strong>
<details><summary aria-label="Show answer to question 8: Does enabling the VS Code Ollama provider automatically enable MCP retrieval?" title="Show answer to question 8: Does enabling the VS Code Ollama provider automatically enable MCP retrieval?">&#8203;</summary>

No. The model provider and MCP retrieval are separate integrations.

</details>
</div>

<br>

## Further reading

- [MCP architecture](https://modelcontextprotocol.io/docs/learn/architecture)
  introduces clients, servers and protocol layers. The project's
  [adapter guide](../../technical/repo_mcp.md) defines its actual boundaries.
