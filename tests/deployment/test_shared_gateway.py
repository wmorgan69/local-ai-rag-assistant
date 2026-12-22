from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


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
