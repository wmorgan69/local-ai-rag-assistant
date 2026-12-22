import re
import shlex
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_ci_smoke_uses_defined_and_prebuilt_compose_services():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    compose = yaml.safe_load((ROOT / "deploy/docker/compose.yaml").read_text(encoding="utf-8"))
    steps = {step["name"]: step for step in workflow["jobs"]["compose"]["steps"]}
    build = shlex.split(steps["Build application image"]["run"])
    build_services = build[build.index("build") + 1 :]
    smoke = steps["Smoke test application startup and health"]["run"]
    up_line = next(line for line in smoke.splitlines() if line.startswith('"${compose[@]}" up '))
    up_services = [part for part in shlex.split(up_line)[2:] if not part.startswith("-")]
    services = compose["services"]
    assert set(build_services) <= services.keys()
    assert set(up_services) <= services.keys()
    built_images = {services[service]["image"] for service in build_services}
    assert all(
        service["image"] in built_images
        for name in up_services
        if "build" in (service := services[name])
    )


def test_ci_smoke_checks_the_configured_streamlit_health_route():
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = {step["name"]: step for step in workflow["jobs"]["compose"]["steps"]}
    smoke = steps["Smoke test application startup and health"]["run"]
    dockerfile = (ROOT / "deploy/docker/streamlit/Dockerfile").read_text(encoding="utf-8")
    base_path = re.search(r"--server\.baseUrlPath=([^\s\"']+)", dockerfile)
    assert base_path is not None
    paths = re.findall(r"http://\$address(/[^\"]+)", smoke)
    assert len(paths) == 2
    assert all(path == f"/{base_path.group(1)}/_stcore/health" for path in paths)


def test_shared_gateway_routes_and_checks_browser_requests():
    config = (ROOT / "deploy/docker/gateway/nginx.conf").read_text()
    assert "location = / " in config
    assert "location /streamlit/ " in config
    assert "location /avalonia/ " in config
    assert "streamlit:8501" in config
    assert "desktop-display:6080" in config
    assert "resolver @DNS_RESOLVER@" in config
    assert "@APP_PORT@" in config
    assert "$valid_host" in config
    assert "$valid_upgrade_origin" in config
    assert "proxy_set_header Upgrade $http_upgrade" in config
    assert "frame-ancestors 'none'" in config


def test_optional_desktop_does_not_gate_shared_gateway():
    compose = (ROOT / "deploy/docker/compose.yaml").read_text()
    overlay = (ROOT / "deploy/docker/compose.avalonia.yaml").read_text()
    gateway = compose.split("  ui-gateway:", 1)[1].split("  mcp:", 1)[0]
    assert "dockerfile: deploy/docker/gateway/Dockerfile" in gateway
    assert "APP_PORT: ${APP_PORT:-8501}" in gateway
    assert "avalonia" not in gateway
    assert "avalonia-gateway:" not in overlay
    assert "  ui-gateway:\n    networks:\n      - desktop-backplane" in overlay
    assert "127.0.0.1:${APP_PORT:-8501}:8080" in gateway


def test_streamlit_is_configured_for_gateway_prefix():
    dockerfile = (ROOT / "deploy/docker/streamlit/Dockerfile").read_text()
    assert "--server.baseUrlPath=streamlit" in dockerfile


def test_unavailable_frontend_explains_streamlit_only_mode():
    config = (ROOT / "deploy/docker/gateway/nginx.conf").read_text()
    landing = (ROOT / "deploy/docker/gateway/index.html").read_text()
    assert "Streamlit-only" in config
    assert "Streamlit-only" in landing
    assert "Streamlit may still be available at /streamlit/" in config
    assert "error_page 502 503 504 = /streamlit-unavailable" in config
    assert "error_page 502 503 504 = /avalonia-unavailable" in config


def test_gateway_image_checks_nginx_configuration_at_build_time():
    dockerfile = (ROOT / "deploy/docker/gateway/Dockerfile").read_text()
    assert "RUN /bin/sh /usr/local/bin/ui-gateway-start.sh -t" in dockerfile
    assert "&& rm -f /tmp/nginx.conf" in dockerfile
