FROM python:3.11.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/packages/python/src

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && addgroup --gid 1000 appgroup \
    && adduser --disabled-password --gecos "" --uid 1000 --gid 1000 app \
    && mkdir -p /repository \
    && chown app:appgroup /repository \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY packages/python/src/rag_repo/core ./packages/python/src/rag_repo/core
COPY packages/python/src/rag_repo/__init__.py ./packages/python/src/rag_repo/__init__.py

USER app
ENTRYPOINT ["python", "-m", "rag_repo.core.repository"]
