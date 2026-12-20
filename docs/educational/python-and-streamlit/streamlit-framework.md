# Streamlit framework: UI, reruns and state

Streamlit lets a Python script describe an interactive browser interface.
This project uses it for the repository selector, index controls, question
form, answer and source display. Start with the
[application structure](getting-started.md) before following this guide.

## How interaction works

Streamlit reruns the script when users interact with widgets. Ordinary local
variables belong to a run; `st.session_state` can retain values for a
browser session across reruns. A widget key can associate its value with that
state. A form batches its widget changes until submission.

```mermaid
flowchart TD
accTitle: Streamlit interaction and session state
accDescr: Submitting a question form triggers a rerun. Streamlit reads session state and uses its API client to submit or poll a job; the API runs the work and returns status, answer and sources for display.
    User[User changes controls] --> Form[Submit question form]
    Form --> Rerun[Streamlit script reruns]
    Rerun --> State[Read and update session state]
    State --> Client[Streamlit API client]
    Client -->|Authenticated HTTP| API[FastAPI service]
    API --> Worker[API job and answer worker]
    Worker --> API
    API --> Client
    Client --> Display[Render status, answer and sources]
```

This is a conceptual view, not a promise that an answer completes in one
rerun. In [`question_panel`](../../../apps/streamlit/src/rag_ui/app.py), the question is a
`text_area` inside a form, and the submit control changes between Ask and
Stop according to the answer-job state.

## A small example

This is a teaching example, **not** the application's production UI:

```python
import streamlit as st

with st.form("example"):
    name = st.text_input("Name")
    submitted = st.form_submit_button("Remember")

if submitted:
    st.session_state["greeting_name"] = name

if "greeting_name" in st.session_state:
    st.write("Hello,", st.session_state["greeting_name"])
```

Save it separately and run it using `streamlit run` if you want to experiment.
Do not paste untrusted repository content into a command or execute indexed
code. Session state is not a permanent database and does not replace the
project's persistent index storage.

### Follow an interaction

1. On the first run, the form appears and `submitted` is false. No greeting
   has been stored yet.
2. The user types `Ada` and selects Remember. Submission causes a rerun; the
   script receives the submitted value and stores it under `greeting_name`.
3. On later reruns in the same session, the greeting can still be displayed
   from session state, even when `submitted` is false on that run.

Try submitting a different name. The stored value changes to the new input.
An independent browser session has its own session state; it should not be
treated as shared durable storage.

## Background work and clear states

Long-running retrieval and answer work is managed by
[`answer_worker.py`](../../../packages/python/src/rag_repo/api/answer_worker.py) in the API
process. Streamlit submits jobs and polls their status through its authenticated
API client, while keeping its own job references and display state in session
state; it does not access the worker directly. Stop sends a cancellation request,
but backend termination is not guaranteed immediately. The UI also reports
missing models, stale indexes and errors instead of implying a question
succeeded.

For intended desktop and mobile layouts, see the
[UX references](../../ux/README.md); the concept images are not evidence of
the current rendering.

## Review questions

Select a chevron to reveal the answer.

<div>
<strong>1. What generally happens when a user interacts with a Streamlit widget?</strong>
<details><summary aria-label="Show answer to question 1: What generally happens when a user interacts with a Streamlit widget?" title="Show answer to question 1: What generally happens when a user interacts with a Streamlit widget?">&#8203;</summary>

The script reruns. Forms batch their widget changes until submission.

</details>
</div>

<div>
<strong>2. What happens to an ordinary local variable on a later rerun?</strong>
<details><summary aria-label="Show answer to question 2: What happens to an ordinary local variable on a later rerun?" title="Show answer to question 2: What happens to an ordinary local variable on a later rerun?">&#8203;</summary>

The script recreates it; it does not by itself retain the prior run's value.

</details>
</div>

<div>
<strong>3. Why use <code>st.session_state</code> for an active answer job?</strong>
<details><summary aria-label="Show answer to question 3: Why use st.session_state for an active answer job?" title="Show answer to question 3: Why use st.session_state for an active answer job?">&#8203;</summary>

It retains session-specific job information across reruns.

</details>
</div>

<div>
<strong>4. What does the example store after the user submits a name?</strong>
<details><summary aria-label="Show answer to question 4: What does the example store after the user submits a name?" title="Show answer to question 4: What does the example store after the user submits a name?">&#8203;</summary>

It stores the submitted value under `greeting_name` in session state.

</details>
</div>

<div>
<strong>5. Is session state a durable shared database?</strong>
<details><summary aria-label="Show answer to question 5: Is session state a durable shared database?" title="Show answer to question 5: Is session state a durable shared database?">&#8203;</summary>

No. It belongs to a browser session and does not replace persistent storage.

</details>
</div>

<div>
<strong>6. Where is the application&#x27;s question form defined?</strong>
<details><summary aria-label="Show answer to question 6: Where is the application&#x27;s question form defined?" title="Show answer to question 6: Where is the application&#x27;s question form defined?">&#8203;</summary>

In `question_panel` in `apps/streamlit/src/rag_ui/app.py`.

</details>
</div>

<div>
<strong>7. Why is a Stop request not proof that inference has stopped?</strong>
<details><summary aria-label="Show answer to question 7: Why is a Stop request not proof that inference has stopped?" title="Show answer to question 7: Why is a Stop request not proof that inference has stopped?">&#8203;</summary>

Cancellation is requested, but backend termination may not be immediate or
confirmed.

</details>
</div>

<div>
<strong>8. Do UX concept images prove the current UI renders that way?</strong>
<details><summary aria-label="Show answer to question 8: Do UX concept images prove the current UI renders that way?" title="Show answer to question 8: Do UX concept images prove the current UI renders that way?">&#8203;</summary>

No. They describe intended design; inspect the running UI for current behavior.

</details>
</div>

<br>

Next: [testing and libraries](testing-and-libraries.md).

## Further reading

- [Streamlit: session state](https://docs.streamlit.io/develop/concepts/architecture/session-state)
  explains reruns and state in the framework; consult the project's pinned
  version for its actual behavior.
