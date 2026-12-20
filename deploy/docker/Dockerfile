FROM node:22.23.5-alpine AS mermaid-assets

WORKDIR /app/apps/streamlit/src/rag_ui/mermaid
COPY apps/streamlit/src/rag_ui/mermaid/package*.json ./
COPY apps/streamlit/src/rag_ui/mermaid/copy-asset.mjs ./
RUN npm ci --ignore-scripts && npm run build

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
    && mkdir -p /tmp/app /run/secrets \
    && chown app:appgroup /tmp/app /run/secrets \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-streamlit.txt ./
RUN pip install --no-cache-dir -r requirements-streamlit.txt
COPY apps/streamlit/src/rag_ui ./apps/streamlit/src/rag_ui
COPY packages/python/src/rag_repo/__init__.py ./packages/python/src/rag_repo/__init__.py
COPY packages/python/src/rag_repo/api/__init__.py ./packages/python/src/rag_repo/api/__init__.py
COPY packages/python/src/rag_repo/api/auth.py ./packages/python/src/rag_repo/api/auth.py
COPY --from=mermaid-assets /app/apps/streamlit/src/rag_ui/static/mermaid.min.js ./apps/streamlit/src/rag_ui/static/mermaid.min.js
COPY .streamlit/config.toml ./.streamlit/config.toml

USER app
EXPOSE 8501
CMD ["streamlit", "run", "apps/streamlit/src/rag_ui/app.py", "--server.address=0.0.0.0", "--server.port=8501"]
