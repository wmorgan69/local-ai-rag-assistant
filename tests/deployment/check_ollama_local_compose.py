"""Statically verify the optional localhost-only Ollama Compose override."""

import json
import subprocess

COMPOSE_FILE = "deploy/docker/compose.yaml"
LOCAL_OVERRIDE = "deploy/docker/compose.ollama-local.yaml"
SUPPORTED_OVERRIDES = (
    (),
    ("deploy/docker/compose.git.yaml",),
    ("deploy/docker/compose.gpu.yaml",),
    (
        "deploy/docker/compose.git.yaml",
        "deploy/docker/compose.gpu.yaml",
    ),
    ("deploy/docker/compose.podman-gpu.yaml",),
    (
        "deploy/docker/compose.git.yaml",
        "deploy/docker/compose.podman-gpu.yaml",
    ),
)


def render(*overrides: str) -> dict:
    command = ["docker", "compose", "--profile", "mcp", "-f", COMPOSE_FILE]
    for override in overrides:
        command.extend(("-f", override))
    command.extend(("config", "--format", "json"))
    result = subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def assert_localhost_only_port(config: dict) -> None:
    ports = config["services"]["ollama"].get("ports", [])
    assert len(ports) == 1, f"Expected exactly one Ollama port mapping: {ports!r}"
    port = ports[0]
    assert port["host_ip"] == "127.0.0.1", f"Not loopback-bound: {port!r}"
    assert str(port["published"]) == "11434", f"Unexpected host port: {port!r}"
    assert port["target"] == 11434, f"Unexpected container port: {port!r}"
    assert port["protocol"] == "tcp", f"Unexpected protocol: {port!r}"


def verify_configuration(overrides: tuple[str, ...]) -> None:
    private = render(*overrides)
    private_services = private["services"]
    ollama = private_services["ollama"]
    assert not ollama.get("ports"), (
        f"Base Ollama configuration must not publish ports: {ollama.get('ports')!r}"
    )
    assert private_services["app"]["environment"]["OLLAMA_URL"] == ("http://ollama:11434")
    assert private_services["mcp"]["network_mode"] == "none"
    assert any(volume["source"] == "ollama-models" for volume in ollama["volumes"])
    assert {volume["source"] for volume in private_services["app"]["volumes"]}.issuperset(
        {"index-data", "embedding-models"}
    )

    exposed = render(*overrides, LOCAL_OVERRIDE)
    exposed_services = exposed["services"]
    assert_localhost_only_port(exposed)

    # The opt-in file may add only Ollama's localhost-bound published port.
    exposed_services["ollama"].pop("ports", None)
    assert exposed == private, (
        f"Opt-in override changed unrelated Compose configuration for {overrides!r}"
    )


def main() -> None:
    for overrides in SUPPORTED_OVERRIDES:
        verify_configuration(overrides)
    print(
        "Verified private-by-default and localhost-only Ollama configuration "
        "for local/managed Git and CPU/Docker GPU/Podman GPU combinations."
    )


if __name__ == "__main__":
    main()
