---
applyTo: "packages/python/src/**/*.py,apps/streamlit/src/**/*.py,tests/**/*.py,deploy/docker/**,.github/workflows/**"
---

# Testing rules

- For behavior changes and fixes, write focused tests from the requirements before implementation. Run them first and verify that they fail for the expected reason, then implement and refactor with the tests passing. Test observable behavior rather than implementation details.
- For exploratory work or changes without a practical automated test, record the reason and alternative validation. If a test cannot be run or its expected initial failure cannot be verified, report that limitation rather than claiming a verified red phase.
- Test introduced behavior and meaningful failures with small deterministic fixtures, temporary repositories and stubbed embeddings/models. Do not require a live model in normal CI.
- Run `python -m ruff check .`, `python -m ruff format --check .` and `python -m pytest` for executable changes.
- On Windows, validate Compose with `docker compose --env-file .env -f deploy\docker\compose.yaml config` and build the image when deployment changes. Record limitations if Docker or model downloads are unavailable.
- For UI changes check important states and desktop/mobile behavior; distinguish automated tests, real-model integration and visual inspection.
