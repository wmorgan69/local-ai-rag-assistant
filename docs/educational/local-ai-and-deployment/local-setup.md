# Local AI and deployment: Ollama, Docker Compose and VS Code

The project demonstrates local inference for the API-backed Streamlit answer
workflow,
with an optional MCP retrieval service and a separate, opt-in VS Code
connection to the project's Ollama service.

![Declared Docker and Podman Compose topology showing the Podman UI gateway, Streamlit, API, Ollama, persistent data, isolated MCP and optional VS Code loopback mapping; Docker and Windows credential deployment are not verified.](../../diagrams/docker-compose.svg)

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

Select a chevron to reveal the answer.

<div>
<strong>1. What does the Streamlit app do in the local workflow?</strong>
<details><summary aria-label="Show answer to question 1: What does the Streamlit app do in the local workflow?" title="Show answer to question 1: What does the Streamlit app do in the local workflow?">&#8203;</summary>

It provides the UI and calls the API. The API manages indexes and can ask
Ollama to answer using retrieved evidence.

</details>
</div>

<div>
<strong>2. Which service serves the Streamlit answer model?</strong>
<details><summary aria-label="Show answer to question 2: Which service serves the Streamlit answer model?" title="Show answer to question 2: Which service serves the Streamlit answer model?">&#8203;</summary>

Ollama serves the selected local answer model.

</details>
</div>

<div>
<strong>3. What does the optional MCP service return?</strong>
<details><summary aria-label="Show answer to question 3: What does the optional MCP service return?" title="Show answer to question 3: What does the optional MCP service return?">&#8203;</summary>

It returns indexed excerpts to a client, not generated answers.

</details>
</div>

<div>
<strong>4. Does the base Compose configuration publish Ollama to the host?</strong>
<details><summary aria-label="Show answer to question 4: Does the base Compose configuration publish Ollama to the host?" title="Show answer to question 4: Does the base Compose configuration publish Ollama to the host?">&#8203;</summary>

No. The API contacts Ollama over the backend Compose network.

</details>
</div>

<div>
<strong>5. Does VS Code host access automatically add repository retrieval to chat?</strong>
<details><summary aria-label="Show answer to question 5: Does VS Code host access automatically add repository retrieval to chat?" title="Show answer to question 5: Does VS Code host access automatically add repository retrieval to chat?">&#8203;</summary>

No. Host access is opt-in and the model connection does not automatically
provide RAG retrieval.

</details>
</div>

<div>
<strong>6. Why keep the UI on a trusted local interface?</strong>
<details><summary aria-label="Show answer to question 6: Why keep the UI on a trusted local interface?" title="Show answer to question 6: Why keep the UI on a trusted local interface?">&#8203;</summary>

It has no authentication and can expose sensitive repository content.

</details>
</div>

<div>
<strong>7. Can a model download require network access even when inference is local?</strong>
<details><summary aria-label="Show answer to question 7: Can a model download require network access even when inference is local?" title="Show answer to question 7: Can a model download require network access even when inference is local?">&#8203;</summary>

Yes. Initial asset downloads may need network access; inference can run locally
once the required assets are available.

</details>
</div>

<div>
<strong>8. What should you verify before enabling host access?</strong>
<details><summary aria-label="Show answer to question 8: What should you verify before enabling host access?" title="Show answer to question 8: What should you verify before enabling host access?">&#8203;</summary>

Follow the opt-in guide, check loopback and platform forwarding behavior, and
confirm the client provider and model.

</details>
</div>

<br>

Continue with [Ollama and models](ollama-and-models.md).

## Further reading

- [Docker Compose: how Compose works](https://docs.docker.com/compose/intro/compose-application-model/)
  explains services, networks and volumes.
- [Ollama quickstart](https://docs.ollama.com/quickstart) introduces the model
  service; use the project deployment guide for its actual configuration.
