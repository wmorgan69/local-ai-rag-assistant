# Python fundamentals through the repository assistant

Start here before the [application structure guide](getting-started.md).
You need only a basic familiarity with running commands. By the end, you
should be able to read simple Python values, conditions, loops, functions and
errors, then recognize those ideas in this project. The examples below are
small teaching examples, not copies of application code.

You can run each Python code block independently in a Python interpreter or
save it in a separate local `.py` file and run `python <filename>`. Expected
output is shown in comments. Never execute code from a repository merely
because it was indexed.

## 1. Values and variables

A **value** is data; a **variable** gives a value a name. Python determines the
type of a value at runtime. Strings contain text, integers represent whole
numbers, and booleans are either `True` or `False`.

```python
path = "guide.md"       # string
start_line = 4          # integer
end_line = 6
is_current = True       # boolean

print(path)             # guide.md
print(end_line - start_line + 1)  # 3
print(is_current)       # True
```

The `+ 1` counts both endpoints: lines 4, 5 and 6. The example uses
one-based line numbers, as the project does for source references.

## 2. Collections and iteration

A **list** is an ordered collection. A **dictionary** associates keys with
values. A `for` loop visits each item; indentation marks the code belonging
to the loop.

```python
sources = [
    {"path": "guide.md", "start_line": 4},
    {"path": "settings.py", "start_line": 9},
]

for source in sources:
    print(source["path"], source["start_line"])
# guide.md 4
# settings.py 9
```

Here `source` refers to each dictionary in turn. `source["path"]` looks up a
key; asking for a missing key with square brackets raises `KeyError`. Lists
preserve their order, but an item's position does not explain where it came
from. A source path and line range carry that provenance.

## 3. Conditions and functions

An `if` statement chooses behavior based on a condition. A **function** names
a reusable operation, accepts inputs called parameters and can return a value.

```python
def inclusive_line_count(start: int, end: int) -> int:
    if start < 1 or end < start:
        raise ValueError("Invalid line range")
    return end - start + 1


print(inclusive_line_count(4, 6))  # 3
```

`return` sends the result to the caller. The annotations describe expected
types; Python does not automatically enforce them. The check rejects an
invalid range rather than returning a misleading result. This function counts
*line numbers*; it does not read a file.

## 4. Exceptions and tests

An **exception** signals that an operation could not meet its contract.
`raise` creates one; a caller may catch a specific expected exception:

```python
def inclusive_line_count(start: int, end: int) -> int:
    if start < 1 or end < start:
        raise ValueError("Invalid line range")
    return end - start + 1


try:
    print(inclusive_line_count(6, 4))
except ValueError as error:
    print(error)  # Invalid line range
```

Catch an error only when the caller can handle or report it. Hiding errors can
make a failed operation look successful. Tests check expected results and
failures; see [testing and libraries](testing-and-libraries.md).

## 5. Modules and project data

A Python **module** is a file containing definitions. A package groups related
modules. For example, `rag_repo.core.chunking` handles splitting text, while the
separate Streamlit and MCP adapters use shared functionality from
[`rag_repo.core`](../../../packages/python/src/rag_repo/core/). This separation lets the same
repository behavior serve different clients.

### Named data and immutability

[`Chunk`](../../../packages/python/src/rag_repo/core/chunking.py) is a frozen dataclass with
`path`, `start_line`, `end_line` and `text` fields. A dataclass generates common
methods from its field definitions. Frozen instances prevent ordinary field
assignment after creation, making it easier to reason about source metadata
alongside the text it describes.

[`split_file`](../../../packages/python/src/rag_repo/core/chunking.py) validates chunk size and
overlap, then returns chunks with one-based line ranges. The ranges locate
text in the original file; a chunk can begin or end in the middle of a line.
The [RAG pipeline guide](../rag-and-search/rag-pipeline.md) explains why that
provenance matters.

For example, `split_file` raises `ValueError` if overlap is not smaller than
the chunk size. Callers must decide how to report a failure rather than
treating an invalid index as successful.

## Review questions

Select a chevron to reveal the answer.

<div>
<strong>1. How many lines are in the inclusive range 2 through 5?</strong>
<details><summary aria-label="Show answer to question 1: How many lines are in the inclusive range 2 through 5?" title="Show answer to question 1: How many lines are in the inclusive range 2 through 5?">&#8203;</summary>

Four: `5 - 2 + 1`.

</details>
</div>

<div>
<strong>2. How many times would the example loop run if there were three sources?</strong>
<details><summary aria-label="Show answer to question 2: How many times would the example loop run if there were three sources?" title="Show answer to question 2: How many times would the example loop run if there were three sources?">&#8203;</summary>

Three times, once per list item.

</details>
</div>

<div>
<strong>3. What does <code>inclusive_line_count(4, 6)</code> return?</strong>
<details><summary aria-label="Show answer to question 3: What does inclusive_line_count(4, 6) return?" title="Show answer to question 3: What does inclusive_line_count(4, 6) return?">&#8203;</summary>

It returns `3`, counting both endpoints.

</details>
</div>

<div>
<strong>4. What happens when the illustrative function receives a reversed range?</strong>
<details><summary aria-label="Show answer to question 4: What happens when the illustrative function receives a reversed range?" title="Show answer to question 4: What happens when the illustrative function receives a reversed range?">&#8203;</summary>

It raises `ValueError` rather than returning a misleading count.

</details>
</div>

<div>
<strong>5. Does an annotation such as <code>start: int</code> enforce an integer at runtime?</strong>
<details><summary aria-label="Show answer to question 5: Does an annotation such as start: int enforce an integer at runtime?" title="Show answer to question 5: Does an annotation such as start: int enforce an integer at runtime?">&#8203;</summary>

No. It communicates an intended type; checks still need to validate input.

</details>
</div>

<div>
<strong>6. Why catch a specific exception instead of silently ignoring every error?</strong>
<details><summary aria-label="Show answer to question 6: Why catch a specific exception instead of silently ignoring every error?" title="Show answer to question 6: Why catch a specific exception instead of silently ignoring every error?">&#8203;</summary>

A specific handler can report or handle an expected failure without hiding
unrelated failures.

</details>
</div>

<div>
<strong>7. How does advancing by <code>end - overlap</code> affect adjacent chunks?</strong>
<details><summary aria-label="Show answer to question 7: How does advancing by end - overlap affect adjacent chunks?" title="Show answer to question 7: How does advancing by end - overlap affect adjacent chunks?">&#8203;</summary>

It repeats overlapping text between neighbors, retaining some boundary context.

</details>
</div>

<div>
<strong>8. Which <code>Chunk</code> fields locate a passage?</strong>
<details><summary aria-label="Show answer to question 8: Which Chunk fields locate a passage?" title="Show answer to question 8: Which Chunk fields locate a passage?">&#8203;</summary>

The path and one-based line range locate it; `text` contains the excerpt.

</details>
</div>

<br>

Continue with [Python and the application structure](getting-started.md).

## Further reading

- [The Python tutorial](https://docs.python.org/3/tutorial/) covers language
  fundamentals for readers already familiar with programming.
- [W3Schools Python Tutorial](https://www.w3schools.com/python/) offers
  additional introductory examples and exercises.
