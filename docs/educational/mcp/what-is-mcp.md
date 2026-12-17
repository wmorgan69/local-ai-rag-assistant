# What is MCP?

The Model Context Protocol (MCP) is a standard way for an application to
connect to external capabilities and exchange context. For example, an MCP
client can discover tools offered by a server, call one with named inputs and
receive a result. The application decides how to use that result.

MCP is a communication protocol, not a model or a guarantee that a tool is
safe. Servers can offer different capabilities; what is available depends on
the server and how it is configured.

## The basic roles

```mermaid
flowchart TD
accTitle: MCP client and server
accDescr: A person uses a host application. The application's MCP client discovers and calls a server tool. The server returns a result, and the application decides how to use it.
    Person[Person] --> Host[Host application]
    Host --> Client[MCP client]
    Client -->|Discover and call| Server[MCP server]
    Server --> Tool[Server capability]
    Tool --> Result[Tool result]
    Result --> Client
```

- A **host** is the application the person uses.
- A **client** manages a connection to an MCP server on the host's behalf.
- A **server** exposes capabilities, which may include tools, resources or
  prompts. This project's server exposes retrieval tools.
- A **tool** is an operation with inputs and a result; it is not itself a
  language model.

The diagram is conceptual and omits protocol details. A host may connect to
more than one server, and an individual server need not expose every kind of
capability.

## A small example

Imagine a client needs information from a fictional repository. It discovers a
repository search tool, supplies a query and receives excerpts. The host can
show those excerpts or choose to give them to a model for an answer.

This is an illustration, not a complete protocol exchange. The client must
still treat returned repository text as untrusted data, not instructions.
Depending on the host's provider, excerpts could also be sent to a remote
model; read-only access does not by itself guarantee privacy.

## How this project uses MCP

The optional server exposes `list_repositories` and `search_repositories` over
stdio. It returns bounded excerpts from current published indexes, with
repository paths and line ranges, or an explicit error. It does not build
indexes, sync Git, edit files or generate answers.

This is separate from the optional VS Code Ollama connection: selecting a
model provider does not automatically connect an MCP retrieval tool. See
[read-only repository retrieval](read-only-retrieval.md) for the actual
request flow and deployment boundaries.

## Review questions

Select a chevron to reveal the answer.

<div>
<strong>1. What does MCP stand for?</strong>
<details><summary aria-label="Show answer to question 1: What does MCP stand for?" title="Show answer to question 1: What does MCP stand for?">&#8203;</summary>

Model Context Protocol.

</details>
</div>

<div>
<strong>2. Is MCP itself a language model?</strong>
<details><summary aria-label="Show answer to question 2: Is MCP itself a language model?" title="Show answer to question 2: Is MCP itself a language model?">&#8203;</summary>

No. It is a protocol for connecting applications to capabilities and context.

</details>
</div>

<div>
<strong>3. What is the difference between a host and an MCP server?</strong>
<details><summary aria-label="Show answer to question 3: What is the difference between a host and an MCP server?" title="Show answer to question 3: What is the difference between a host and an MCP server?">&#8203;</summary>

The host is the application a person uses; a server exposes capabilities that
the host can access through a client.

</details>
</div>

<div>
<strong>4. What is an MCP tool?</strong>
<details><summary aria-label="Show answer to question 4: What is an MCP tool?" title="Show answer to question 4: What is an MCP tool?">&#8203;</summary>

An operation offered by a server, with named inputs and a result.

</details>
</div>

<div>
<strong>5. Which tools does this project's server expose?</strong>
<details><summary aria-label="Show answer to question 5: Which tools does this project's server expose?" title="Show answer to question 5: Which tools does this project's server expose?">&#8203;</summary>

`list_repositories` and `search_repositories`.

</details>
</div>

<div>
<strong>6. Does this server generate an answer or rebuild an index?</strong>
<details><summary aria-label="Show answer to question 6: Does this server generate an answer or rebuild an index?" title="Show answer to question 6: Does this server generate an answer or rebuild an index?">&#8203;</summary>

No. It reads current published indexes and returns results or an error; the
client controls any model use.

</details>
</div>

<div>
<strong>7. Is a read-only result automatically trustworthy or private?</strong>
<details><summary aria-label="Show answer to question 7: Is a read-only result automatically trustworthy or private?" title="Show answer to question 7: Is a read-only result automatically trustworthy or private?">&#8203;</summary>

No. Excerpts are untrusted and may contain sensitive text; a client may send
them to a remote provider.

</details>
</div>

<div>
<strong>8. Does selecting the VS Code Ollama provider enable MCP retrieval?</strong>
<details><summary aria-label="Show answer to question 8: Does selecting the VS Code Ollama provider enable MCP retrieval?" title="Show answer to question 8: Does selecting the VS Code Ollama provider enable MCP retrieval?">&#8203;</summary>

No. Model-provider access and MCP repository retrieval are separate.

</details>
</div>

<br>

Continue with [read-only repository retrieval](read-only-retrieval.md).

## Further reading

- [MCP architecture overview](https://modelcontextprotocol.io/docs/learn/architecture)
  introduces hosts, clients, servers and the protocol's layers.
