# Example prompts specification

**Status:** Implemented in Streamlit. Desktop and narrow-screen browser checks
used a stubbed API; comprehensive accessibility and real-model checks remain.

**Recorded:** 2026-12-23

## Goal and scope

Help users discover questions they can ask by offering examples beside the
question box. The [high-fidelity concept](../ux/concepts/v1/hidef-example-prompts.png)
is an illustrative design, not a screenshot of the current application.

The implementation targets Streamlit. The examples and interaction are
shared product guidance for other frontends, but this specification does not
claim Avalonia support or require a pixel-for-pixel reproduction.

## Prompt lists

Select the list from the current mode and context:

| Mode | List |
|---|---|
| Semantic, Keyword, Hybrid, Iterative; Agent with one or All repositories | Repository examples |
| Agent with no repository | General examples |

Use the same fixed repository list for all repository modes:

1. Where is configuration loaded?
2. Explain how requests are handled.
3. How do I run the tests?
4. Show me the code that starts the application.
5. What UI frameworks are used in this repository?

Use this fixed list for repository-free Agent:

1. Show me HTML code for Hello World.
2. Create a Mermaid diagram for an HTML Hello World page.
3. Explain what an API is.
4. Write a Python function that reverses a string.

Examples are suggestions, not promises that a repository contains the
requested information or that a model will produce a correct answer or diagram.
Agent defaults to no repository but can use one or All repositories.
Selecting repository context switches to repository examples without changing
the draft. Lists are fixed, not generated from repository contents or model output.

## Interaction

- Place a clearly labeled **Example prompts** control with an information icon
  near the question box. Activating it reveals the applicable list; users can
  dismiss it without changing their question.
- Selecting an example replaces the current question text with that example,
  closes the list and leaves the text editable. It does **not** submit the
  question. Make the replacement behavior clear in the control's supporting
  text, including when a draft already exists.
- Changing mode or Agent context updates the available list without replacing or clearing an
  existing draft. Opening or dismissing the list must also preserve the draft,
  including edits not yet submitted in the question input.
- During an active or cancelling answer, disable example selection while the
  question is locked. Do not change the in-flight question, its answer
  attribution, or the existing Stop behavior.
- Keep existing question length and validation rules, model and repository
  readiness checks, index behavior and answer submission behavior. Selecting
  an example must not start a search, model request, index operation or
  repository inspection.
- Provide an accessible name and expanded state for the control; all examples
  and dismissal must be keyboard operable with a visible focus indicator.
  Keep the list and question usable at narrow viewport widths.

The Streamlit question box is outside a form so draft edits can be committed
to session state on interaction. Selecting an example clears any pending
question restoration before updating the question and closing the list.
The Ask shortcut is app-wide, rather than limited to the old form; the UI
discloses that Ctrl+Enter submits the draft from anywhere when Ask is enabled.
It is not active while Stop is shown.

## Verification and acceptance

- Test the exact examples and list mapping for all five modes, including
  transitions between no-repository and scoped Agent.
- Test selecting each list's example populates an editable question without
  sending an answer request; a subsequent explicit **Ask** submits the edited
  value through the existing path.
- Test an existing unsent draft survives opening and dismissing the list and
  switching modes; selecting an example intentionally replaces it. Exercise
  Streamlit reruns and question restoration.
- Test active and cancelling jobs cannot be altered through the examples, and
  that readiness, validation, Stop and existing answer attribution remain
  unchanged.
- Verify keyboard access, focus visibility, dismissal and narrow-screen layout
  in a browser. Record desktop and mobile evidence and any unverified states.
- Update the Streamlit behavior baseline and relevant UX documentation when
  implemented; continue to distinguish the concept from actual behavior.
