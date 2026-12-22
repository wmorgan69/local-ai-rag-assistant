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
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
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

<details><summary>What does MCP stand for?</summary>

> Model Context Protocol.

</details>

<details><summary>Is MCP itself a language model?</summary>

> No. It is a protocol for connecting applications to capabilities and context.
> A host can separately choose whether to give the returned context to a model.

</details>

<details><summary>What is the difference between a host and an MCP server?</summary>

> The host is the application a person uses; a server exposes capabilities that
> the host can access through a client. The client manages the connection on
> the host's behalf.

</details>

<details><summary>What is an MCP tool?</summary>

> An operation offered by a server, with named inputs and a result. For example,
> this project's search tool accepts a query and returns indexed excerpts or an
> error.

</details>

<details><summary>Which tools does this project's server expose?</summary>

> `list_repositories` and `search_repositories`. The first provides discovery;
> the second searches a current published index.

</details>

<details><summary>Does this server generate an answer or rebuild an index?</summary>

> No. It reads current published indexes and returns results or an error; the
> client controls any model use.

</details>

<details><summary>Is a read-only result automatically trustworthy or private?</summary>

> No. Excerpts are untrusted and may contain sensitive text; a client may send
> them to a remote provider.

</details>

<details><summary>Does selecting the VS Code Ollama provider enable MCP retrieval?</summary>

> No. Model-provider access and MCP repository retrieval are separate.
> Connecting one does not automatically configure the other.

</details>

<br>

Continue with [read-only repository retrieval](read-only-retrieval.md).

## Further reading

- [MCP architecture overview](https://modelcontextprotocol.io/docs/learn/architecture)
  introduces hosts, clients, servers and the protocol's layers.
