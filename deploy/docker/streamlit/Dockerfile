FROM python:3.11.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/packages/python/src:/app/apps/streamlit/src \
    HOME=/tmp/app \
    HF_HOME=/models/huggingface

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && addgroup --gid 1000 appgroup \
    && adduser --disabled-password --gecos "" --uid 1000 --gid 1000 app \
    && mkdir -p /tmp/app /run/secrets /data/chat-history \
    && chown app:appgroup /tmp/app /run/secrets /data/chat-history \
    && chmod 700 /data/chat-history \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY deploy/docker/python-build-requirements.txt requirements-streamlit.txt ./
RUN python -m pip install --no-cache-dir --require-hashes -r python-build-requirements.txt \
    && pip install --no-cache-dir -r requirements-streamlit.txt \
    && python -m pip uninstall --yes pip setuptools wheel \
    && test -d /usr/local/lib/python3.11/ensurepip \
    && rm -r /usr/local/lib/python3.11/ensurepip
COPY apps/streamlit/src/rag_ui ./apps/streamlit/src/rag_ui
COPY packages/python/src/rag_repo/__init__.py ./packages/python/src/rag_repo/__init__.py
COPY packages/python/src/rag_repo/api/__init__.py ./packages/python/src/rag_repo/api/__init__.py
COPY packages/python/src/rag_repo/api/auth.py ./packages/python/src/rag_repo/api/auth.py
COPY .streamlit/config.toml ./.streamlit/config.toml

USER app
EXPOSE 8501
CMD ["streamlit", "run", "apps/streamlit/src/rag_ui/app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.baseUrlPath=streamlit"]
