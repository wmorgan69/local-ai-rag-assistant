# How repository agents work

This guide describes the repository's development agents: the coordinator and
reviewers used to help contributors build and assess changes. They are separate
from the RAG application's retrieval and MCP features. Agent instructions guide
their work; they do not grant permissions, replace human review, or guarantee a
correct result.

## Guidance and roles

[AGENTS.md](../../AGENTS.md) sets repository-wide standards and the workflow.
Scoped [testing](../../.github/instructions/testing.instructions.md),
[Python](../../.github/instructions/python.instructions.md), and
[documentation](../../.github/instructions/documentation.instructions.md)
instructions apply according to the files and work involved.

| Agent | Responsibility |
|---|---|
| [build-review-rebuild](../../.github/agents/build-review-rebuild.agent.md) | Coordinates implementation, validation, independent reviews, fixes and final reporting. |
| [code-reviewer](../../.github/agents/code-reviewer.agent.md) | Reviews correctness, regressions, tests and documentation. |
| [security-reviewer](../../.github/agents/security-reviewer.agent.md) | Reviews affected trust boundaries, dependencies and security risks. |
| [ux-reviewer](../../.github/agents/ux-reviewer.agent.md) | Reviews affected user journeys, responsive behavior and accessibility. |

Reviewers are read-only and independent of the implementation. The coordinator
requests code review and, when applicable, security and UX reviews. It shares
the changed paths, revision, relevant guidance and existing validation evidence;
reviewers expand their inspection when there is concrete evidence of risk.
Findings are triaged, related fixes are validated, and affected reviewers are
asked to re-review. Missing reviews and evidence are reported, not assumed.

## Agent workflow

![Agent workflow: plan, build, validate and review; address actionable findings before reporting and a human decision.](../diagrams/agents/development/agent-review-workflow.svg)

The following reference diagram shows the review and publishing stages in more
detail. It does not show the test-first cycle described below. Its PR step
applies only when publication is explicitly authorized, and its validation
list is illustrative: run the checks applicable to the change. Use this
repository's agent and testing instructions for the current workflow.

![Agentic workflow: plan, implement, validate, review and address findings before a human merge decision.](../diagrams/agents/development/agentic-workflow.svg)

## Test-first development

For behavior changes and fixes, the build workflow follows a practical
red-green-refactor cycle:

1. **Specify:** Identify observable requirements and meaningful failure cases.
2. **Red:** Write a focused test before implementation, run it and confirm that
   it fails for the expected reason.
3. **Green:** Make the smallest appropriate change that makes the test pass.
4. **Refactor:** Improve the code without changing the behavior, keeping tests
   passing. Repeat for other relevant cases.

![Test-first cycle: specify, test for an expected failure, implement, refactor and repeat for additional cases.](../diagrams/agents/development/test-first-workflow.svg)

For example, a request to reject an invalid configuration should first produce a
test asserting the expected error at the relevant boundary. A failure caused
by an unrelated import or setup error is not evidence that the requirement is
missing. Tests should exercise behavior rather than duplicate implementation
details. Use deterministic fixtures and stub models where appropriate; normal
CI should not require a live model.

Exploratory work and changes without a practical automated test can use an
alternative validation approach. Record the reason and the evidence. If the
test or its expected initial failure cannot be verified, report that limitation
instead of claiming a verified red phase.

## Validation and handoff

During development, run the smallest relevant checks; before completion, run
the applicable checks in the [testing instructions](../../.github/instructions/testing.instructions.md).
The handoff records exact commands and results, documentation changes, review
findings, unavailable checks and remaining risks. User-visible changes also
need applicable desktop/mobile evidence; missing visual inspection must not be
reported as a pass.

The [pull request template](../../.github/pull_request_template.md) captures the
handoff. Publication and merging require a human decision; agent reviews do not
replace human approval or configured repository checks.

## Agents and GitHub checks

Agent reviews and GitHub Actions are separate. The repository's validation
workflow runs checks such as Python tests, lint, Compose and presentation
validation; a separate workflow runs security scans. The example status image
in [Git workflows](git-workflows.md#example-pull-request-status) is a snapshot,
not proof that a current change has passed or that every merge requirement is
satisfied. Check the actual pull request and repository rules for current
results and requirements.
