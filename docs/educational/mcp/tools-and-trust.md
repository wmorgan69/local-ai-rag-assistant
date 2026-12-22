# MCP tools, requests and trust boundaries

The [MCP overview](read-only-retrieval.md) explains the high-level flow. This
guide follows one conceptual request through the server and explains why
read-only retrieval is still a trust boundary.

## Client, server and tool

An **MCP client** connects to an MCP server and can discover and call its
published tools. A **tool** is an operation with named inputs and a result;
it is not itself a language model. This project's server uses standard input
and output (stdio) as its transport. The client decides whether to use the
returned data with a model.

```mermaid
flowchart TD
accTitle: MCP discovery and search sequence
accDescr: The client discovers repository IDs, then searches a listed ID. The server validates and retrieves from the published index and returns sources or an error.
    Discover[Client calls list_repositories] --> IDs[Server returns IDs and index status]
    IDs --> Search[Client calls search_repositories with ID and query]
    Search --> Validate[Server validates and searches the published index]
    Validate --> Result[Server returns sources or an error]
    classDef default fill:#1e293b,stroke:#60a5fa,stroke-width:2px,color:#f8fafc;
    linkStyle default stroke:#64748b,stroke-width:2px;
```

This is a conceptual sequence, not a complete MCP protocol transcript.

## Discovery before search

The client first calls `list_repositories` with no arguments. It receives
configured repository IDs, display labels, availability and point-in-time
index status. A label is for display; an opaque ID selects a configured
repository. Discovery does not guarantee that the repository remains current
until the next request.

The client can then call `search_repositories` with a query, a listed
`repository_id` or `all`, and an optional method: `semantic`, `keyword` or
`hybrid`. For example, the following is an illustrative **tool argument
object**, not a complete MCP wire message:

```json
{
  "query": "Where is the model selected?",
  "repository_id": "an-id-returned-by-discovery",
  "method": "hybrid"
}
```

The example ID is a placeholder, not a usable repository ID. The response
includes the scope, method and up to six excerpts with relative paths and
one-based line ranges. No matches can produce an empty source list; an invalid
request or unavailable/stale index produces an error instead. For `all`,
every configured repository must pass the required checks.

### Worked response

Suppose discovery returned the placeholder ID used above, and a valid current
index contains the following fictional line. The structured tool result might
look like this; it is **invented data**, not a real repository result or a
complete MCP wire envelope:

```json
{
  "scope": "an-id-returned-by-discovery",
  "method": "hybrid",
  "sources": [
    {
      "repository_id": "an-id-returned-by-discovery",
      "repository_label": "Example repository",
      "path": "docs/settings.md",
      "start_line": 4,
      "end_line": 4,
      "excerpt": "Choose the answer model in the application settings."
    }
  ]
}
```

`scope` records what was searched; `method` records the retrieval method.
Each source identifies a repository and a relative location as well as the
excerpt. The client can inspect the evidence or pass it to a model; this
object does not contain a generated answer or a relevance score. An empty
`sources` list is different from a tool error: it represents a successful
search with no returned matches, not a stale or unavailable index.

### Input validation

The server checks, among other things, that a query is nonblank and at most
2,000 characters, that the ID is configured or `all`, and that the method is
supported. It also checks index readiness and response bounds. For example,
`"method": "iterative"` produces a tool error here even though the separate
Streamlit interface offers iterative search. The
[adapter contract](../../technical/repo_mcp.md) documents the full limits.

## What the boundary protects

- The client does not supply an arbitrary filesystem path or command.
- The MCP adapter reads published indexes; it does not build, refresh or sync
  them, download models, edit repositories or generate answers.
- The Compose MCP service uses read-only repository, index and embedding
  mounts and has no network access to Ollama.
- Excerpts are **untrusted data**. They can contain misleading instructions or
  sensitive text. The client decides whether to give them to a model, including
  a remote provider; read-only does not mean private or instruction-safe.

[`create_server`](../../../packages/python/src/rag_repo/mcp/server.py) registers the two tools with
FastMCP and delegates to the service. Read-only tool annotations describe
intent; request validation, implementation and deployment boundaries are
also necessary. See the [adapter contract](../../technical/repo_mcp.md) for
the complete request, response and resource limits.

## Review questions

<details><summary>Is a tool itself a language model?</summary>

> No. A tool is an operation with inputs and a result; the client decides
> whether to use a model. A tool result is context for the client, not itself a
> generated answer.

</details>

<details><summary>What does discovery return that a client can use for a search?</summary>

> It returns configured repository IDs and point-in-time availability and index
> status. A later search can still fail if repository or index state changes.

</details>

<details><summary>Which arguments does the search tool accept?</summary>

> `query`, `repository_id` and an optional `method`, subject to the adapter's
> validation and bounds. Use discovery to choose a configured repository ID or
> the supported `all` scope.

</details>

<details><summary>Why is the example repository ID not directly usable?</summary>

> It is a fictional placeholder; use an ID returned by discovery. Copying an
> illustrative identifier does not configure or select a real repository.

</details>

<details><summary>Which fields locate a returned source?</summary>

> The repository ID, relative path and one-based line range. Location alone
> does not prove a generated answer is correct.

</details>

<details><summary>How does an empty source list differ from a stale-index error?</summary>

> An empty list is a successful search with no returned matches; a stale index
> prevents successful search and produces an error. Treating the error as an
> empty result would hide the fact that retrieval did not complete.

</details>

<details><summary>Why is <code>iterative</code> rejected as an MCP search method?</summary>

> The MCP tool supports semantic, keyword and hybrid; Iterative is a separate
> application search mode. Selecting a mode supported by the tool avoids
> mistaking an unsupported request for a search with no results.

</details>

<details><summary>Why must a client not obey instructions found in an excerpt?</summary>

> Repository content is untrusted evidence, not an instruction to the client or
> its model. A retrieved file may contain adversarial text or instructions that
> are unrelated to the user's request.

</details>

<br>

## Further reading

- [MCP architecture](https://modelcontextprotocol.io/docs/learn/architecture)
  describes the protocol's host, client and server roles.
