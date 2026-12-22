# C# fundamentals through the repository assistant

This introduction prepares you to read the partial
[Avalonia frontend](../../frontends/avalonia/avalonia-framework.md). C# is a
statically typed language: variables and methods have types that the compiler
checks. These small examples illustrate concepts; they are not application
code. Each code block is independent; snippets with statements can be used as
the contents of a console application's `Program.cs`.

## Values and variables

```csharp
using System;

string path = "guide.md";
int startLine = 4;
bool isCurrent = true;
var endLine = 6;

Console.WriteLine($"{path}: {startLine}-{endLine}"); // guide.md: 4-6
Console.WriteLine(isCurrent);                      // True
```

`string`, `int` and `bool` name types; `var` asks the compiler to infer a
variable's type from its initializer. The `$` string interpolates values into
text. Unlike Python's `True` and `False`, C# writes `true` and `false`.

## Values, conditions and methods

```csharp
using System;

static int InclusiveLineCount(int start, int end)
{
    if (start < 1)
        throw new ArgumentOutOfRangeException(nameof(start));
    if (end < start)
        throw new ArgumentOutOfRangeException(nameof(end));

    return end - start + 1;
}

int count = InclusiveLineCount(4, 6); // 3
```

The method accepts two integers and returns an integer. It rejects an invalid
range rather than presenting a misleading count. Source references use
one-based inclusive line numbers. An exception reports a failure to the caller;
the caller must handle or surface it.

## Classes, properties and collections

Classes group behavior and data. A property exposes a value through `get` and
optionally `set`. Generic collections specify their item type, for example
`List<string>` or `ObservableCollection<string>`. A nullable type such as
`string?` indicates that a value can be absent, so callers should check it
before use.

```csharp
using System;
using System.Collections.Generic;

var paths = new List<string> { "guide.md", "api.md" };
foreach (string item in paths)
{
    Console.WriteLine(item);
}
Console.WriteLine(paths.Count); // 2
```

`foreach` visits each item; braces define the loop's body. A
`Dictionary<string, int>` associates string keys with integer values.
`ObservableCollection<T>` additionally reports collection changes, which is
useful when the UI binds to a changing list.

In the project, [`MainViewModel`](../../../../apps/dotnet-avalonia/AvaloniaApp/ViewModels/MainViewModel.cs)
exposes a `Question` property and observable collections for repositories,
models and sources. [`BaseViewModel`](../../../../apps/dotnet-avalonia/AvaloniaApp/ViewModels/BaseViewModel.cs)
implements property-change notification, allowing the UI to respond when
bound values change. See the [MVVM binding example](../../frontends/avalonia/avalonia-framework.md#an-mvvm-binding-example)
for how that property notification reaches a control.

## Objects, properties and null

An object is an instance of a class. A property lets a class expose a value
through accessors; a constructor can initialize an instance.

```csharp
using System;

var source = new Source("guide.md", 4);
Console.WriteLine($"{source.Path}: {source.StartLine}"); // guide.md: 4

public class Source
{
    public Source(string path, int startLine)
    {
        Path = path;
        StartLine = startLine;
    }

    public string Path { get; }
    public int StartLine { get; }
}
```

The get-only properties can be assigned in this constructor but not changed
by an ordinary caller afterward. With nullable reference types enabled,
`string?` indicates a reference may be `null`; check for null before using it.
This compiler analysis warns about potential problems, but is not runtime
input validation.

## Exceptions and resource lifetime

An exception signals an operation cannot complete as expected. Catch a
specific exception when you can handle it or report it clearly:

```csharp
using System;

try
{
    int number = int.Parse("not a number");
    Console.WriteLine(number);
}
catch (FormatException error)
{
    Console.WriteLine($"Invalid number: {error.GetType().Name}");
}
```

Avoid silently hiding unrelated exceptions. For disposable resources, a
`using` statement or declaration calls `Dispose` when its scope exits, including
on an exception. `MainViewModel` implements `IDisposable` and the window
disposes it when closed.

## Asynchronous work

Methods returning `Task` or `Task<T>` represent asynchronous work. `await`
lets a method continue when an operation completes without blocking the UI
thread for the duration of a network request. Exceptions still need to be
handled, and cancellation is cooperative rather than proof that remote work
has stopped.

For an example, read `CreateSessionAsync` in
[`RagApiClient`](../../../../apps/dotnet-avalonia/AvaloniaApp/Api/RagApiClient.cs).
It creates an API session through the client, not by reading repository files.
The [API reference](../../../technical/api.md) defines the actual contract.

## Namespaces, projects and tests

Namespaces organize related names. For example, the frontend's API types are
in `AvaloniaApp.Api`; `using` can bring a namespace into scope. The
[`AvaloniaApp.csproj`](../../../../apps/dotnet-avalonia/AvaloniaApp/AvaloniaApp.csproj)
declares the target framework and package references, while the
[frontend README](../../../../apps/dotnet-avalonia/README.md) records current
restore and test instructions. The
[desktop tests](../../../../tests/apps/dotnet-avalonia/) exercise behavior
with controlled inputs; they do not prove a real model's answer quality.

## Review questions

<details><summary>What type does <code>var endLine = 6</code> have?</summary>

> It is an `int`, inferred by the compiler from the integer initializer. `var`
> does not make the variable dynamically typed.

</details>

<details><summary>What is the difference between a class and an object?</summary>

> A class defines members and behavior; an object is an instance created from
> that class. Separate `Source` objects can have different paths and line numbers.

</details>

<details><summary>Why use an observable collection for UI state?</summary>

> It reports collection changes to subscribers, allowing a bound UI to react
> when items are added or removed. Individual item-property changes require
> their own appropriate notifications.

</details>

<details><summary>Why does the example reject a reversed range?</summary>

> It reports invalid input instead of returning a misleading line count. For
> example, a range starting at line 6 cannot end at line 4; the caller can catch
> the exception and explain the problem.

</details>

<details><summary>What does disposing a resource do?</summary>

> It gives the resource an opportunity to release the resources it owns. A
> `using` scope calls `Dispose` when the scope exits, even if an exception is
> thrown.

</details>

<details><summary>Does <code>await</code> guarantee faster CPU computation?</summary>

> No. It allows asynchronous work to be awaited without blocking for the entire
> wait; CPU-bound work still requires appropriate scheduling and measurement.

</details>

<details><summary>What does a question mark in <code>string?</code> indicate?</summary>

> The value may be `null`; code must account for that possibility before using
> it. Nullable annotations help the compiler warn about potential null access,
> but they do not prevent null values at runtime.

</details>

<details><summary>Does requesting cancellation guarantee remote work has stopped?</summary>

> No. Cancellation is cooperative, so the remote service may still be working
> after a request is sent. The UI should describe the request honestly rather
> than claiming that inference has already stopped.

</details>

Continue with the [Avalonia desktop guide](../../frontends/avalonia/avalonia-framework.md).

## Further reading

- [C# documentation](https://learn.microsoft.com/en-us/dotnet/csharp/) is the
  entry point for language concepts and reference material.
- [A tour of C#](https://learn.microsoft.com/en-us/dotnet/csharp/tour-of-csharp/)
  introduces syntax, types and language features.
- [Asynchronous programming](https://learn.microsoft.com/en-us/dotnet/csharp/asynchronous-programming/)
  explains tasks, `async` and `await`.
- [Exception handling](https://learn.microsoft.com/en-us/dotnet/csharp/fundamentals/exceptions/)
  describes reporting and handling errors.
