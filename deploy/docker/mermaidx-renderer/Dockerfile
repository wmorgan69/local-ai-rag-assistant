FROM --platform=linux/amd64 python:3.11.18-slim-trixie@sha256:0601b079dbe4641570f9a6f8094aa12f927dca72f81bf7419fb32fd40184dbcb
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY deploy/docker/mermaidx-renderer/requirements.txt /opt/renderer/requirements.txt
COPY deploy/docker/mermaidx-renderer/WEBENCODINGS-LICENSE.txt /opt/renderer/licenses/WEBENCODINGS-LICENSE.txt
COPY deploy/docker/mermaidx-renderer/QUICKJS-NOTICES.txt /opt/renderer/licenses/QUICKJS-NOTICES.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r /opt/renderer/requirements.txt \
    && python -m pip uninstall -y setuptools wheel packaging pip \
    && dpkg --remove mount \
    && groupadd --gid 1000 renderer-client \
    && useradd --uid 10001 --gid 1000 --no-create-home --shell /usr/sbin/nologin renderer \
    && mkdir -p /run/mermaid \
    && chown 10001:1000 /run/mermaid \
    && chmod 0710 /run/mermaid
COPY apps/mermaidx-renderer/worker.py apps/mermaidx-renderer/server.py /opt/renderer/
USER 10001:1000
WORKDIR /opt/renderer
ENTRYPOINT ["python", "-I", "/opt/renderer/server.py"]
