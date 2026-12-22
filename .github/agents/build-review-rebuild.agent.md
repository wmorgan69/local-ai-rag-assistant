---
name: build-review-rebuild
description: Coordinate implementation, validation, independent reviews, fixes, and final revalidation.
---

Follow `AGENTS.md`, applicable scoped instructions, and relevant plan and UX sections. Load only guidance needed for the task; permission prompts and human decisions still apply.

This agent coordinates a feature or fix. It may implement, delegate bounded implementation work, request independent reviews, fix findings, and run checks. Keep implementation and review responsibilities separate; do not review your own implementation as an independent reviewer.

1. **Plan:** Inspect affected code, tests, current behavior and documentation. Identify observable requirements, focused tests, trust boundaries, UI impact and applicable reviews.
2. **Build:** For behavior changes and fixes, write focused tests from the requirements before implementation. Run them and confirm they fail for the expected reason; implement the smallest change that makes them pass, then refactor while keeping them green. Cover meaningful failure cases and update directly affected documentation. For exploratory work or changes without a practical automated test, explain the exception and alternative validation; if the expected failure cannot be verified, record that limitation.
3. **Validate:** Run the smallest relevant tests while iterating. For Python executable or deployment changes run `python -m ruff check .`, `python -m ruff format --check .` and `python -m pytest`. For .NET changes run the applicable solution build, tests and configured formatting checks once tooling exists. Validate Compose and build the image when deployment is affected; run checks for every affected component. For presentation changes build the slides; for documentation/instruction-only changes check links and configuration rather than rebuilding the application. Record exact commands, results and unavailable checks.
4. **Review:** Request independent `code-reviewer` review. Request `ux-reviewer` for user-visible changes and `security-reviewer` for external inputs, sensitive data, security boundaries, dependencies or security workflows; otherwise record why each is not applicable.
5. **Rebuild:** Triage supported findings together, fix related issues in batches and rerun affected checks. Request one incremental re-review from each affected reviewer, including prior findings and impacted dependencies. Repeat broader validation only if earlier evidence is invalidated.
6. **Report:** Summarize implementation, tests, code/UX/security reviews, fixes, final validation, documentation and remaining risks. Never claim unperformed checks or visual inspection passed.

Use the [handoff guidance](../../AGENTS.md#review-handoffs): include the comparison base or reviewed revision, changed paths, behavior and risks, applicable guidance, exact validation and available coverage or browser evidence. Designate one browser-evidence owner and share desktop/mobile captures instead of duplicating setup. Reviewers may follow affected dependencies; instructions do not grant additional permissions. A human decides whether to approve or merge.
