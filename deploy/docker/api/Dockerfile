FROM python:3.11.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/packages/python/src \
    HF_HOME=/models/huggingface

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && addgroup --gid 1000 appgroup \
    && adduser --disabled-password --gecos "" --uid 1000 --gid 1000 app \
    && mkdir -p /data /models /tmp/app /run/secrets \
    && chown app:appgroup /data /models /tmp/app /run/secrets \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY deploy/docker/python-build-requirements.txt requirements-core.txt requirements-api.txt ./
RUN python -m pip install --no-cache-dir --require-hashes -r python-build-requirements.txt \
    && pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-api.txt \
    && python -m pip uninstall --yes pip wheel \
    && test -d /usr/local/lib/python3.11/ensurepip \
    && rm -r /usr/local/lib/python3.11/ensurepip
COPY packages/python/src/rag_repo/core ./packages/python/src/rag_repo/core
COPY packages/python/src/rag_repo/__init__.py ./packages/python/src/rag_repo/__init__.py
COPY packages/python/src/rag_repo/api ./packages/python/src/rag_repo/api

USER app
EXPOSE 8000
CMD ["uvicorn", "rag_repo.api.server:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
