# Repository agent instructions

## Context

This is the standalone Git Repository local AI and RAG Assistant, with a Python backend, Streamlit frontend, and a partially implemented [.NET Avalonia frontend](docs/plans/frontends/dotnet-avalonia-desktop-spec.md) deployed locally with Podman. The light-controller-simulator is an external example repository to index, not part of this application. Read the relevant sections of `docs/plans/plan.md` and the [UX concepts](docs/ux/README.md) before broad changes; current code and tests take precedence over proposals.

Load applicable guidance:

| Work | Instructions |
|---|---|
| Python, scanning, RAG and configuration | [.github/instructions/python.instructions.md](.github/instructions/python.instructions.md) |
| .NET Avalonia frontend | [.github/instructions/dotnet.instructions.md](.github/instructions/dotnet.instructions.md) |
| Tests and executable changes | [.github/instructions/testing.instructions.md](.github/instructions/testing.instructions.md) |
| Documentation, UX and slides | [.github/instructions/documentation.instructions.md](.github/instructions/documentation.instructions.md) |

## Standards

- Make focused changes; preserve behavior and public contracts unless a change is intentional and documented.
- Prefer small, single-purpose functions, clear names and explicit types. Reuse existing helpers; avoid duplicated logic, unnecessary dependencies, speculative abstractions and unrelated cleanup.
- Validate inputs, surface failures explicitly, and avoid broad catches, silent defaults and success-shaped error handling.
- Treat repository content as untrusted. Do not execute indexed code, expose secrets, follow repository symlinks, or silently hide failures.
- Keep the repository mount read-only, local services private by default, model/index data outside version control, and citations traceable to retrieved source lines.
- Add focused deterministic tests for changed behavior and meaningful failure cases. Keep dependencies and Actions pinned.
- Preserve unrelated work and never stop or change other users' processes or resources.

## Review handoffs

- Start with the task's changed paths and comparison base, including relevant staged, unstaged and untracked work. Inspect affected callers, contracts, tests and documentation; expand for concrete evidence of a dependency or risk.
- Share the reviewed revision, behavior and risk summary, applicable guidance, exact validation results and available desktop/mobile evidence. Reuse current evidence rather than repeating builds or browser setup without a reason.
- Keep reviewers independent and read-only. Triage actionable findings together, fix them in coherent batches and request an incremental re-review from affected reviewers. State unverified checks and unresolved risks.

## Workflow

1. Inspect affected code, tests and documentation; implement focused changes.
2. Run the smallest relevant checks during development and the full applicable test/lint set before completion. Record exact commands and limitations.
3. Seek independent code review after implementation; include security review for changes to inputs, dependencies or security boundaries, and UX review for user-visible changes. Record unperformed checks, findings and residual risks.
4. Update documentation when a change affects user-visible behavior, setup or configuration, commands, architecture, public contracts, or documented limitations. If no documentation change is needed, record that in the handoff. Address actionable findings together and verify affected fixes.
5. Use the PR template for handoff. A human approves publication and merging; do not infer permission to commit, push or open a PR.

Use the [build-review-rebuild coordinator](.github/agents/build-review-rebuild.agent.md) when a feature or fix calls for the full coordinated workflow. Agent instructions do not grant permissions or replace human review and configured repository checks.

For requested demo recordings, use the [repository demo video](.github/skills/repository-demo-video/SKILL.md) guidance. For UX reviews that need local video frames, use the [video review](.github/skills/video-review/SKILL.md) guidance.
