# Python fundamentals through the repository assistant

Start here before the [application structure guide](getting-started.md).
You need only a basic familiarity with running commands. By the end, you
should be able to read Python values, collections, functions, classes and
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
API and MCP adapter use shared functionality from
[`rag_repo.core`](../../../../packages/python/src/rag_repo/core/). Streamlit
instead calls the API. This separation lets different clients use repository
behavior without the UI reading the core directly.

### Named data and immutability

[`Chunk`](../../../../packages/python/src/rag_repo/core/chunking.py) is a frozen dataclass with
`path`, `start_line`, `end_line` and `text` fields. A dataclass generates common
methods from its field definitions. Frozen instances prevent ordinary field
assignment after creation, making it easier to reason about source metadata
alongside the text it describes.

[`split_file`](../../../../packages/python/src/rag_repo/core/chunking.py) validates chunk size and
overlap, then returns chunks with one-based line ranges. The ranges locate
text in the original file; a chunk can begin or end in the middle of a line.
The [RAG pipeline guide](../../rag-and-search/rag-pipeline.md) explains why that
provenance matters.

For example, `split_file` raises `ValueError` if overlap is not smaller than
the chunk size. Callers must decide how to report a failure rather than
treating an invalid index as successful.

## 6. Slices, comprehensions and optional values

A slice selects a range of items: the start is included and the stop is
excluded. A list comprehension builds a new list by evaluating an expression
for each matching item.

```python
paths = ["guide.md", "notes.txt", "api.md"]
first_two = paths[0:2]
markdown_paths = [path for path in paths if path.endswith(".md")]

print(first_two)       # ['guide.md', 'notes.txt']
print(markdown_paths)  # ['guide.md', 'api.md']
```

`None` represents the absence of a value. Test it explicitly with `is None`;
an empty string or zero can also be false in a condition, but neither is
`None`. For instance, an absent result and an empty result may need different
messages.

```python
selected_path: str | None = None
if selected_path is None:
    print("No path selected")
```

## 7. Mutability, classes and dataclasses

Lists and dictionaries are mutable: their contents can change after creation.
Assignment gives another name to the same object; use a copy when changes
should be independent.

```python
paths = ["guide.md"]
alias = paths
copy = paths.copy()
alias.append("api.md")
print(paths)  # ['guide.md', 'api.md']
print(copy)   # ['guide.md']
```

Classes group data and behavior; an instance is one value created from a
class. A dataclass is useful for data with named fields. This example defines
its own class and does not access a repository:

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class Source:
    path: str
    start_line: int


source = Source("guide.md", 4)
print(source.path)  # guide.md
```

`frozen=True` prevents ordinary reassignment of fields; it does not
automatically make mutable objects stored inside those fields immutable.
Compare this teaching example with the project's `Chunk` dataclass above.

## 8. Resource management and asynchronous work

A context manager's `with` block performs cleanup when the block exits, even
if an exception occurs. Here an in-memory stream illustrates the pattern
without opening a repository file:

```python
from io import StringIO

with StringIO("first line\nsecond line") as stream:
    print(stream.readline().strip())  # first line

print(stream.closed)  # True
```

An `async def` function produces a coroutine; `await` lets asynchronous code
wait for an operation. It does not automatically make CPU-bound work faster
or guarantee that a remote operation stopped when cancellation is requested.
The [application structure guide](getting-started.md) shows where the API and
its workers fit; see Python's
[asyncio documentation](https://docs.python.org/3/library/asyncio.html) for
the language and runtime details.

## Review questions

<details><summary>How many lines are in the inclusive range 2 through 5?</summary>

> Four: `5 - 2 + 1`.
> Both endpoints count, so the lines are 2, 3, 4 and 5.

</details>

<details><summary>How many times would the example loop run if there were three sources?</summary>

> Three times, once per list item.
> The loop visits each source in order, assigning it to `source` for that pass.

</details>

<details><summary>What does <code>inclusive_line_count(4, 6)</code> return?</summary>

> It returns `3`, counting both endpoints.
> The included lines are 4, 5 and 6.

</details>

<details><summary>What happens when the illustrative function receives a reversed range?</summary>

> It raises `ValueError` rather than returning a misleading count. A caller can
> catch that specific exception and report that the start must not exceed the end.

</details>

<details><summary>Does an annotation such as <code>start: int</code> enforce an integer at runtime?</summary>

> No. It communicates an intended type to readers and analysis tools; checks
> still need to validate input at runtime.

</details>

<details><summary>Why catch a specific exception instead of silently ignoring every error?</summary>

> A specific handler can report or handle an expected failure without hiding
> unrelated failures. For example, catching `ValueError` for an invalid range
> does not silently suppress a different programming error.

</details>

<details><summary>How does advancing by <code>end - overlap</code> affect adjacent chunks?</summary>

> It repeats overlapping text between neighbors, retaining some boundary context.
> A passage split near the end of one chunk can therefore also appear at the
> beginning of the next.

</details>

<details><summary>Which <code>Chunk</code> fields locate a passage?</summary>

> The path and one-based line range locate it; `text` contains the excerpt.
> Together they let a reader return to the source rather than relying only on the
> retrieved text.

</details>

<details><summary>What is the difference between an alias and a copy of a list?</summary>

> An alias refers to the same list, so changes through either name are visible
> through the other. A shallow copy is a separate list, although objects inside
> it can still be shared.

</details>

<details><summary>Why use a context manager for a resource?</summary>

> The `with` statement invokes the context manager's exit behavior even when
> the block raises an exception. For a stream, this normally closes the resource.

</details>

<br>

Continue with [Python and the application structure](getting-started.md).

## Further reading

- [The Python tutorial](https://docs.python.org/3/tutorial/) covers language
  fundamentals for readers already familiar with programming.
- [Python data structures](https://docs.python.org/3/tutorial/datastructures.html)
  covers collections, comprehensions and iteration.
- [Python classes](https://docs.python.org/3/tutorial/classes.html) explains
  classes, instances and methods.
- [W3Schools Python Tutorial](https://www.w3schools.com/python/) offers
  additional introductory examples and exercises.
