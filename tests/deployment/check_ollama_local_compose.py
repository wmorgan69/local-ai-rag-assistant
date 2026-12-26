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
    ("deploy/podman/compose.podman-gpu.yaml",),
    (
        "deploy/docker/compose.git.yaml",
        "deploy/podman/compose.podman-gpu.yaml",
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
    assert ollama["image"] == "ollama/ollama:0.40.25", (
        f"Unexpected Ollama image: {ollama['image']!r}"
    )
    assert not ollama.get("ports"), (
        f"Base Ollama configuration must not publish ports: {ollama.get('ports')!r}"
    )
    assert private_services["mcp"]["network_mode"] == "none"
    assert "OLLAMA_URL" not in private_services["streamlit"]["environment"]
    assert set(private_services["streamlit"]["networks"]) == {"ui"}
    assert set(private_services["api"]["networks"]) == {"ui", "backend"}
    assert set(private_services["ollama"]["networks"]) == {"backend"}
    assert private["networks"]["ui"].get("internal") is True
    assert any(volume["source"] == "ollama-models" for volume in ollama["volumes"])
    assert {volume["source"] for volume in private_services["api"]["volumes"]}.issuperset(
        {"index-data", "embedding-models"}
    )
    app_sources = {volume["source"] for volume in private_services["streamlit"]["volumes"]}
    assert "index-data" not in app_sources
    assert "embedding-models" not in app_sources
    assert all(
        volume.get("read_only") is True
        for volume in private_services["api"]["volumes"]
        if volume["target"] in {"/repository"}
    )
    assert all(
        volume.get("read_only") is True
        for volume in private_services["streamlit"]["volumes"]
        if "/run/secrets/" in volume["target"]
    )
    assert all(
        volume.get("read_only") is True
        for volume in private_services["api"]["volumes"]
        if "/run/secrets/" in volume["target"]
    )
    assert all(volume.get("read_only") is True for volume in private_services["mcp"]["volumes"])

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
