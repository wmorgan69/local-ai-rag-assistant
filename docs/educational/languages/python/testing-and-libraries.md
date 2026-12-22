# Python libraries and testing

The assistant combines a small shared Python core with libraries for its
different interfaces and workloads. A **library** supplies reusable code;
a **framework**, such as Streamlit, also shapes how the application is run.
This distinction is useful but not always rigid.

## Follow the dependency boundaries

| Component | Role here | Learn more |
|---|---|---|
| FastAPI API | Authenticated HTTP service for repository, index, model and answer operations | [API guide](../../../technical/api.md) |
| Streamlit | Browser UI and API client; it does not call the core directly | [Streamlit guide](../../frontends/streamlit/streamlit-framework.md) |
| `mcp` / FastMCP | Exposes read-only tools over MCP | [MCP tools guide](../../mcp/tools-and-trust.md) |
| LangChain Hugging Face integration and Sentence Transformers | Create local text embeddings | [Embeddings guide](../../rag-and-search/embeddings-and-faiss.md) |
| FAISS and NumPy | Store/search vectors and handle numeric arrays | [Embeddings guide](../../rag-and-search/embeddings-and-faiss.md) |
| pytest | Runs automated tests | [`tests/`](../../../../tests/) |

[`requirements-core.txt`](../../../../requirements-core.txt) pins shared core
dependencies. [`requirements-api.txt`](../../../../requirements-api.txt) and
[`requirements-mcp.txt`](../../../../requirements-mcp.txt) include that core and
add adapter-specific dependencies.
[`requirements-streamlit.txt`](../../../../requirements-streamlit.txt) lists the
UI's dependencies; the Streamlit app communicates with the API over HTTP
rather than importing the core. The exact files, not this table, are the source
of truth for versions and the complete dependency list.

## What a test can and cannot show

pytest discovers and runs tests. Fixtures prepare inputs such as temporary
repositories, and fake embedding or model implementations let ordinary tests
exercise behavior without a model download or running Ollama. A fake does not
demonstrate the quality or performance of a real model.

### A small test

This self-contained teaching example is separate from the application. Save
it as `test_example.py` in a scratch directory and run
`python -m pytest test_example.py` after installing the project's development
requirements:

```python
import pytest


def inclusive_line_count(start: int, end: int) -> int:
    if start < 1 or end < start:
        raise ValueError("Invalid line range")
    return end - start + 1


def test_counts_both_endpoints():
    assert inclusive_line_count(4, 6) == 3


def test_rejects_reversed_range():
    with pytest.raises(ValueError):
        inclusive_line_count(6, 4)
```

pytest finds the `test_` functions. The first checks a result; the second
passes only if the expected exception occurs. Try changing the expected
result to `2`: that test should fail and report the mismatch. Restore it
before rerunning. This test exercises the example, not the project's chunker.

For a focused example, explore the
[chunking tests](../../../../tests/python/core/test_chunking.py) alongside
[`chunking.py`](../../../../packages/python/src/rag_repo/core/chunking.py). A useful test checks an
observable result or failure, such as a chunk's line range or rejection of an
invalid overlap, not just that a function exists.

From the repository root, after following
[environment setup](getting-started.md#1-create-a-development-environment):

```powershell
python -m pytest
python -m ruff check .
python -m ruff format --check .
```

pytest checks test behavior; Ruff checks lint and formatting rules. These
commands are local checks, not a substitute for real-model evaluation or
deployment validation.

## Review questions

<details><summary>What is the practical difference between a library and a framework?</summary>

> A library supplies reusable code; a framework also shapes how an application
> is run. For example, Streamlit controls the script's rerun model. The boundary
> is not always rigid.

</details>

<details><summary>How do the API and MCP requirements relate to the core requirements?</summary>

> Their requirement files include the shared core and add adapter-specific
> dependencies. Streamlit has its own UI dependencies and calls the API over
> HTTP rather than importing the core.

</details>

<details><summary>What does pytest discover in the small example?</summary>

> The functions whose names begin with `test_`. In this example, one checks the
> inclusive count and the other checks the invalid-range error.

</details>

<details><summary>What does the example&#x27;s <code>pytest.raises(ValueError)</code> check?</summary>

> It checks that the reversed range raises the expected exception. If the call
> does not raise `ValueError`, pytest reports the test as failed.

</details>

<details><summary>What should happen if the expected count changes from <code>3</code> to <code>2</code>?</summary>

> The example's result assertion should fail and report the mismatch. The
> function returns `3` for lines 4 through 6, so an expected value of `2` is wrong.

</details>

<details><summary>Why use temporary repositories and fake models in ordinary tests?</summary>

> They provide controlled inputs and avoid requiring a live model or download.
> This makes failures easier to reproduce without changing a real repository or
> depending on model availability.

</details>

<details><summary>Can a passing fake-model test guarantee a correct real-model answer?</summary>

> No. It exercises application behavior with a controlled substitute, not the
> real model's answer quality. Real-model evaluation still requires checking the
> generated answer against its evidence.

</details>

<details><summary>What does Ruff check in the commands above?</summary>

> Lint rules and formatting; it does not replace tests or deployment checks.
> For example, Ruff cannot establish that an API job produces the right answer.

</details>

<br>

## Further reading

- [pytest: getting started](https://docs.pytest.org/en/stable/getting-started.html)
  introduces test discovery, assertions and execution.
