# Local AI and deployment: Ollama, Docker Compose and VS Code

The project demonstrates local inference for the API-backed Streamlit answer
workflow,
with an optional MCP retrieval service and a separate, opt-in VS Code
connection to the project's Ollama service.

![Docker and Podman Compose topology showing the shared UI gateway, Streamlit, API, Ollama, persistent data, isolated MCP and optional VS Code loopback mapping; live Windows Podman deployment is verified and Docker Desktop/Docker Engine remains untested.](../../diagrams/architecture/docker-compose.svg)

## Components and boundaries

- **Streamlit app:** serves the local browser UI and calls the authenticated
  API; it does not scan repositories, manage indexes or call Ollama directly.
- **API:** reads the configured repository read-only, manages indexes and
  retrieval, and sends answer requests to Ollama.
- **Ollama:** runs the selected local language model. Model data is persisted
  separately from indexes. The base Compose configuration does not publish
  Ollama's API to the host.
- **MCP service:** optional stdio retrieval adapter. It reads current indexes
  and embedding assets read-only and has no network path to Ollama.
- **VS Code Ollama provider:** optional local client connection. Explicitly
  enabling host access publishes Ollama on IPv4 loopback; this chat connection
  does not automatically use RAG.

Docker Compose coordinates the local services, their network and persistent
volumes. It is a local development setup, not a public hosted service. The UI
has no authentication; keep it bound to loopback and do not expose it to
untrusted networks.

## Learn the project startup flow

Start with the repository's [quick start](../../../README.md#quick-start) and
[deployment guide](../../deployment.md). The startup helper validates Compose
configuration and prepares configured models when needed. Model downloads
require network access on initial setup; inference can then run locally.

The VS Code integration is an explicit opt-in. Read the
[VS Code Ollama guide](../../how-to-guide/vscode-ollama.md) before enabling it.
Docker Engine's loopback-only guarantee requires version 28.0.0 or newer;
Podman and VM forwarding behavior should be checked on the actual host.

### Worked example: choosing a connection

Suppose a developer wants a local answer in the Streamlit UI. Streamlit calls
the API, which searches the current index and contacts Ollama on the backend
Compose network; this does not require publishing Ollama's API to the host. If
the developer also wants VS Code chat to use that Ollama service, host access
is a separate opt-in.
Neither choice automatically makes an MCP client's model local. Verify each
client's provider and data handling.

## Explore the implementation

- [`deploy/docker/compose.yaml`](../../../deploy/docker/compose.yaml): default
  service and volume configuration.
- [`deploy/docker/compose.ollama-local.yaml`](../../../deploy/docker/compose.ollama-local.yaml):
  optional host-loopback mapping.
- [`deploy/docker/compose.git.yaml`](../../../deploy/docker/compose.git.yaml):
  managed Git configuration.
- [Docker infrastructure guide](../../technical/docker-infrastructure.md):
  containers, mounts, networks and service boundaries.

## Review questions

<details><summary>What does the Streamlit app do in the local workflow?</summary>

> It provides the UI and calls the API. The API manages indexes and can ask
> Ollama to answer using retrieved evidence.

</details>

<details><summary>Which service serves the Streamlit answer model?</summary>

> Ollama serves the selected local answer model. The API sends it the question
> and selected evidence; the UI presents the returned result.

</details>

<details><summary>What does the optional MCP service return?</summary>

> It returns indexed excerpts to a client, not generated answers. The client
> decides how to use those excerpts and may send them to a model.

</details>

<details><summary>Does the base Compose configuration publish Ollama to the host?</summary>

> No. The API contacts Ollama over the backend Compose network. Host access
> requires the separate opt-in configuration and platform checks.

</details>

<details><summary>Does VS Code host access automatically add repository retrieval to chat?</summary>

> No. Host access is opt-in and the model connection does not automatically
> provide RAG retrieval. A retrieval integration must be configured separately.

</details>

<details><summary>Why keep the UI on a trusted local interface?</summary>

> It has no authentication and can expose sensitive repository content. Local
> binding reduces network exposure, but it does not authenticate local users.

</details>

<details><summary>Can a model download require network access even when inference is local?</summary>

> Yes. Initial asset downloads may need network access; inference can run locally
> once the required assets are available.

</details>

<details><summary>What should you verify before enabling host access?</summary>

> Follow the opt-in guide, check loopback and platform forwarding behavior, and
> confirm the client provider and model. This helps establish both where the
> service is reachable and where the client's prompts and excerpts will go.

</details>

<br>

Continue with [Ollama and models](ollama-and-models.md).

## Further reading

- [Docker Compose: how Compose works](https://docs.docker.com/compose/intro/compose-application-model/)
  explains services, networks and volumes.
- [Ollama quickstart](https://docs.ollama.com/quickstart) introduces the model
  service; use the project deployment guide for its actual configuration.
