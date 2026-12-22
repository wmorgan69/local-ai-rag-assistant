---
applyTo: "packages/python/src/**/*.py,apps/**,tests/**,deploy/docker/**,.github/workflows/**"
---

# Testing rules

- For behavior changes and fixes, write focused tests from the requirements before implementation. Run them first and verify that they fail for the expected reason, then implement and refactor with the tests passing. Test observable behavior rather than implementation details.
- For exploratory work or changes without a practical automated test, record the reason and alternative validation. If a test cannot be run or its expected initial failure cannot be verified, report that limitation rather than claiming a verified red phase.
- Documentation-only changes do not require executable tests unless documentation tests exist.
- Test introduced behavior and meaningful failures with small deterministic fixtures, temporary repositories and stubbed embeddings/models. Do not require a live model in normal CI.
- For Python application or dependency changes, run `python -m ruff check .`, `python -m ruff format --check .` and `python -m pytest`.
- For deployment-only changes, run the startup-script and affected deployment tests, validate Compose, and build and smoke-test affected images. For cross-cutting changes, also run the relevant integration tests; run the full Python suite in CI or before release.
- For .NET changes, run the applicable solution build, focused and full .NET tests, and configured formatting checks once the solution and tooling exist. Record exact commands and unavailable checks; also run Python or deployment checks when those components are affected.
- On Windows, validate Compose with `docker compose --env-file .env -f deploy\docker\compose.yaml config` and build the image when deployment changes. Record limitations if Docker or model downloads are unavailable.
- For UI changes check important states and desktop/mobile behavior; distinguish automated tests, real-model integration and visual inspection.
- For a noVNC desktop deployment, verify loopback exposure, HTTP Host and WebSocket Origin checks, shared-session and reconnect behavior, and relevant keyboard/scaling states. Record host, viewport and unverified accessibility or platform behavior.
