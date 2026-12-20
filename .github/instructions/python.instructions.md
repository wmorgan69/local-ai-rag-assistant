---
applyTo: "packages/python/src/**/*.py,apps/streamlit/src/**/*.py,deploy/docker/**,requirements*.txt"
---

# Python and deployment rules

- Scan only selected, supported text files from the configured repository; honor ignore rules, sensitive-file exclusions, limits, and the read-only mount.
- Treat repository content and model responses as untrusted. Preserve file paths and line provenance, validate model citations, and explain insufficient evidence.
- Persist an index and metadata consistently; a failed rebuild must not replace the last usable index. Reject incompatible or stale indexes.
- Surface model, Git, indexing, filesystem and configuration failures. Do not use unsafe pickle deserialization for index metadata.
- Keep the UI bound to localhost through Compose and do not publish the Ollama port. Document download and offline requirements.
