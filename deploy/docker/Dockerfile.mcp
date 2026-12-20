FROM python:3.11.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/packages/python/src \
    HF_HOME=/models/huggingface

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-core.txt requirements-mcp.txt ./
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-mcp.txt
COPY packages/python/src/rag_repo/core ./packages/python/src/rag_repo/core
COPY packages/python/src/rag_repo/__init__.py ./packages/python/src/rag_repo/__init__.py
COPY packages/python/src/rag_repo/mcp ./packages/python/src/rag_repo/mcp

ENTRYPOINT ["python", "-m", "rag_repo.mcp.server"]
