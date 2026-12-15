FROM node:22.23.5-alpine AS mermaid-assets

WORKDIR /app/src/repo_rag/mermaid
COPY src/repo_rag/mermaid/package*.json ./
COPY src/repo_rag/mermaid/copy-asset.mjs ./
RUN npm ci --ignore-scripts && npm run build

FROM python:3.11.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    HF_HOME=/models/huggingface

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-core.txt requirements-streamlit.txt ./
RUN pip install --no-cache-dir torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-streamlit.txt
COPY src/repo_core ./src/repo_core
COPY src/repo_rag ./src/repo_rag
COPY --from=mermaid-assets /app/src/repo_rag/static/mermaid.min.js ./src/repo_rag/static/mermaid.min.js
COPY .streamlit/config.toml ./.streamlit/config.toml

EXPOSE 8501
CMD ["streamlit", "run", "src/repo_rag/app.py"]
