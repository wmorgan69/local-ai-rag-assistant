---
applyTo: "src/**/*.py,tests/**/*.py,deploy/docker/**,.github/workflows/**"
---

# Testing rules

- Test introduced behavior and meaningful failures with small deterministic fixtures, temporary repositories and stubbed embeddings/models. Do not require a live model in normal CI.
- Run `python -m ruff check .`, `python -m ruff format --check .` and `python -m pytest` for executable changes.
- On Windows, validate Compose with `docker compose --env-file .env -f deploy\docker\compose.yaml config` and build the image when deployment changes. Record limitations if Docker or model downloads are unavailable.
- For UI changes check important states and desktop/mobile behavior; distinguish automated tests, real-model integration and visual inspection.
