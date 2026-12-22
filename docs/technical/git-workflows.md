# Git workflows

## Table of contents

- [Overview](#overview)
- [From a change to a pull request](#from-a-change-to-a-pull-request)
- [Pull request checks](#pull-request-checks)
  - [CI validation](#ci-validation)
  - [Security scanning](#security-scanning)
- [Review, merge and presentation deployment](#review-merge-and-presentation-deployment)
- [Example pull request status](#example-pull-request-status)

## Overview

Changes are proposed through pull requests. The repository's validation and
security workflows run checks, while GitHub repository rules determine which
checks and approvals are required to merge. Those rules are configured outside
the workflow files and can change; verify the current requirements on the
pull request itself.

```mermaid
flowchart LR
    change[Change on a working branch] --> pr[Open or update pull request]
    pr --> ci[CI validation]
    pr --> security[Security scans]
    ci --> gate{Required checks pass}
    security --> gate
    review[Required reviewer approval] --> gate
    gate --> merge[Merge to main]
    merge --> pages[Publish presentation site]
```

The diagram shows the usual pull-request path. A successful workflow does not
by itself grant approval or permission to merge.

## From a change to a pull request

1. Confirm the intended base branch and inspect staged, unstaged and untracked
   changes. Do not assume every task targets `main`.
2. Make the focused change and run the relevant local checks. Keep unrelated
   work out of the pull request.
3. When publication is authorized, push the working branch and open or update
   a pull request against the agreed base branch.
4. Review the pull request's checks and address failures. New commits may
   trigger checks again and can invalidate earlier approvals, depending on
   repository rules.
5. A human reviews the diff and decides when it is ready to merge. Verify
   required approvals, status checks and review conversations in GitHub; do
   not infer merge readiness from green workflow checks alone.

For local test commands, see the [README development and validation
instructions](../../README.md#development-and-validation) and
[testing instructions](../../.github/instructions/testing.instructions.md).

## Pull request checks

### CI validation

The [Validate workflow](../../.github/workflows/ci.yml) runs for pull requests,
pushes to `main` and manual dispatches. Pull-request runs are grouped by
workflow and PR and superseded runs are cancelled; pushes and manual runs
remain independent. It has four validation jobs and a final aggregate gate:

- **Workflow lint** downloads a pinned `actionlint` release, verifies its
  SHA-256 checksum and checks the workflow files.
- **Python validation** uses Python 3.11, installs CPU PyTorch and development
  dependencies, runs Ruff lint and formatting checks, then runs pytest with
  coverage and checks the configured coverage threshold.
- **Compose validation** tests the development startup helper and localhost-only
  Ollama configuration; validates local, managed-Git, MCP and GPU Compose
  configurations; builds the separate API and Streamlit images, optional MCP
  image and managed-sync image; provisions synthetic CI credentials; and runs
  a bounded API/Streamlit startup and health smoke test. The smoke test starts
  the Ollama service but does not pull a model, exercise a browser, build an
  index or verify model-generated answers. Docker CI validation does not
  establish Windows host credential support.
- **Presentation validation** installs Node.js 22 and pinned dependencies,
  builds the presentation and runs its tests, including browser-backed checks.
- **Build and test** requires every preceding validation job to succeed. A
  failed, cancelled or skipped job fails this aggregate gate.

The job timeouts are 10 minutes for workflow lint, 30 for Python, 45 for
Compose, 15 for presentation and 5 for the aggregate gate. Exact check names
shown by GitHub may include the workflow name and event type.

### Security scanning

The [Security scanning workflow](../../.github/workflows/security.yml) runs
for pull requests, pushes to `main`, a weekly schedule (Monday at 05:00 UTC)
and manual dispatch. Its jobs are:

- **Python audit** audits the development, API and locked Mermaid renderer requirements.
  The development audit temporarily excludes `CVE-2026-137940` while Pillow has
  no released fix; the other audits have no such exception. See the
  [advisory and removal criteria](../deployment.md#python-image-advisory-checks).
- **npm audit** checks presentation dependencies at moderate severity.
- **Dependency review** runs only for pull requests and fails on
  moderate-or-higher vulnerabilities in the reviewed dependency changes.
- **CodeQL** analyzes Python and JavaScript/TypeScript.

These scans are separate from the `Validate` workflow. Whether each result is a
required merge check depends on the repository's current rules. Dependency
review does not run on pushes or scheduled security scans.

## Review, merge and presentation deployment

Automated checks do not replace human review. Workflow files cannot establish
GitHub branch protection or prove which approvals are required. Check the
pull request's current review state and repository rules before considering it
ready to merge.

After a push to `main`, the
[Deploy presentation workflow](../../.github/workflows/pages.yml) builds and
tests the Reveal.js site, verifies its packaged demo assets and deploys the
static artifact through the GitHub Pages environment. It can also be started
manually. Pages deployments share a concurrency group, so a newer deployment
can cancel one already in progress. This publishes the presentation and its
selected companion assets, not the Streamlit application or Ollama service.

## Example pull request status

The supplied example shows 11 successful checks, including CI, security
scanning and CodeQL results. In that screenshot, **Validate / Build and test**
is marked **Required**. Check names, counts and required status can vary by
trigger and GitHub configuration; the screenshot does not establish that
review approvals or every merge requirement are satisfied.

![Example pull request status showing 11 successful checks and Validate / Build and test marked Required.](git-workflow-checks.png)
