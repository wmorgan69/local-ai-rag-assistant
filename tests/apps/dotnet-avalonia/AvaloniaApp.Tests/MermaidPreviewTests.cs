using System.Text;
using System.Text.Json;
using System.Xml.Linq;
using AvaloniaApp.Api;
using AvaloniaApp.ViewModels;

namespace AvaloniaApp.Tests;

public sealed class MermaidPreviewTests
{
    [Fact]
    public void ExtractsOnlyCompleteMermaidFencesFromSourceText()
    {
        var excerpt = """
            ```csharp
            var diagram = "```mermaid";
            ```
            ```mermaid
            flowchart LR
              A --> B
            ```
            ~~~mermaid
            sequenceDiagram
              A->>B: hello
            ~~~
            ```mermaid
            incomplete
            """;

        Assert.Equal(
            ["flowchart LR\n  A --> B", "sequenceDiagram\n  A->>B: hello"],
            MermaidFenceExtractor.Extract(excerpt));
    }

    [Fact]
    public void LimitsPreviewCandidates()
    {
        var excerpt = string.Join("\n", Enumerable.Range(1, 5)
            .Select(number => $"```mermaid\nflowchart LR\nA{number}-->B{number}\n```"));

        Assert.Equal(3, MermaidFenceExtractor.Extract(excerpt).Count);
    }

    [Fact]
    public void EmptyMermaidFencesDoNotConsumePreviewBudget()
    {
        var excerpt = "```mermaid\n  \n```\n```mermaid\nflowchart LR\n```";
        Assert.Equal(["flowchart LR"], MermaidFenceExtractor.Extract(excerpt, maximum: 1));
    }

    [Fact]
    public void PresentationExtractsDiagramsFromRetrievedExcerptsNotTheAnswer()
    {
        using var document = JsonDocument.Parse("""
          {"answer":"```mermaid\nflowchart LR\nA-->B\n```",
           "attribution":{"question":"q","model":"m","method":"Semantic","repository_scope":"repo"},
           "sources":[{"repository":"repo","path":"docs/diagram.md","start_line":7,"end_line":12,
             "excerpt":"```mermaid\nflowchart TD\n  Source-->Preview\n```"},
             {"repository":"repo","path":"docs/other.md","start_line":1,"end_line":1,
              "excerpt":"No diagram."}],
           "warnings":[],"evidence_numbers":[1],"incomplete_source_numbers":[],
           "details":{},"timings":{}}
          """);

        var answer = PresentationContract.Answer(document.RootElement);

        Assert.Equal(2, answer.Sources.Count);
        var source = answer.Sources[0];
        Assert.Equal("[1] repo / docs/diagram.md lines 7–12 · Mermaid diagram", source.Header);
        Assert.Equal("```mermaid\nflowchart TD\n  Source-->Preview\n```", source.Excerpt);
        Assert.Equal("flowchart TD\n  Source-->Preview", Assert.Single(source.MermaidDiagrams).Source);
        Assert.Equal("[2] repo / docs/other.md lines 1–1", answer.Sources[1].Header);
    }

    [Fact]
    public async Task PresentationUsesInjectedSharedRendererAndRetainsSourceOnFailure()
    {
        using var document = JsonDocument.Parse("""
          {"answer":"Answer [1]","attribution":{"question":"q","model":"m","method":"Semantic","repository_scope":"repo"},
           "sources":[{"repository":"repo","path":"docs/diagram.md","start_line":1,"end_line":3,
             "excerpt":"```mermaid\nflowchart LR\n```"}],"warnings":[],"evidence_numbers":[],
           "incomplete_source_numbers":[],"details":{},"timings":{}}
          """);
        var renderer = new UnavailableRenderer();
        var answer = PresentationContract.Answer(document.RootElement, renderer);
        using var preview = Assert.Single(Assert.Single(answer.Sources).MermaidDiagrams);

        await preview.RenderAsync(action =>
        {
            action();
            return Task.CompletedTask;
        }, CancellationToken.None);

        Assert.Equal("flowchart LR", renderer.Source);
        Assert.Equal("flowchart LR", preview.Source);
        Assert.Null(preview.PreviewImage);
        Assert.Contains("unavailable", preview.PreviewStatus, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task FailedPreviewCanBeRetriedWithoutConcurrentOrDisposedRequests()
    {
        var renderer = new RetryRenderer();
        using var preview = new MermaidDiagramViewModel("flowchart LR", renderer);
        await preview.RenderAsync(Dispatch, CancellationToken.None);

        Assert.True(preview.ShowRetry);
        Assert.True(preview.RetryCommand.CanExecute(null));
        Assert.Equal("flowchart LR", preview.Source);

        var retry = preview.RetryAsync();
        await renderer.RetryStarted.Task;
        Assert.False(preview.RetryCommand.CanExecute(null));
        Assert.Contains("Rendering", preview.PreviewStatus);
        await preview.RetryAsync();
        Assert.Equal(2, renderer.Calls);

        renderer.RetryResult.SetResult(new MermaidPreviewResult(null, "Still unavailable."));
        await retry;
        Assert.True(preview.RetryCommand.CanExecute(null));
        Assert.Equal("Still unavailable.", preview.PreviewStatus);

        preview.Dispose();
        Assert.False(preview.ShowRetry);
        Assert.False(preview.RetryCommand.CanExecute(null));
        await preview.RetryAsync();
        Assert.Equal(2, renderer.Calls);
    }

    [Fact]
    public async Task CancelledRetryCannotPublishLateResults()
    {
        var renderer = new RetryRenderer();
        using var cancellation = new CancellationTokenSource();
        using var preview = new MermaidDiagramViewModel("flowchart LR", renderer);
        await preview.RenderAsync(Dispatch, cancellation.Token);

        var retry = preview.RetryAsync();
        await renderer.RetryStarted.Task;
        cancellation.Cancel();
        preview.Dispose();
        renderer.RetryResult.SetResult(new MermaidPreviewResult(null, "Late failure."));
        await retry;

        Assert.NotEqual("Late failure.", preview.PreviewStatus);
        Assert.False(preview.ShowRetry);
        Assert.False(preview.RetryCommand.CanExecute(null));
    }

    [Fact]
    public void SourcesBeyondPreviewLimitStillIdentifyDiagrams()
    {
        var sources = Enumerable.Range(1, 4).Select(number => new
        {
            repository = "repo",
            path = $"diagram{number}.md",
            start_line = 1,
            end_line = 3,
            excerpt = $"```mermaid\nflowchart LR\nA{number}-->B{number}\n```"
        });
        using var document = JsonDocument.Parse(JsonSerializer.Serialize(new
        {
            answer = "Answer [1]",
            attribution = new { question = "q", model = "m", method = "Semantic", repository_scope = "repo" },
            sources,
            warnings = Array.Empty<string>(),
            evidence_numbers = Array.Empty<int>(),
            incomplete_source_numbers = Array.Empty<int>(),
            details = new { },
            timings = new { }
        }));

        var answer = PresentationContract.Answer(document.RootElement);

        Assert.All(answer.Sources, source => Assert.Contains("Mermaid diagram", source.Header));
        Assert.Contains("preview limit reached", answer.Sources[3].Header);
        Assert.Equal(3, answer.Sources.Sum(source => source.MermaidDiagrams.Count));
    }

    [Fact]
    public void SourceWithMoreDiagramsThanBudgetIndicatesPreviewLimit()
    {
        var excerpt = string.Join("\n", Enumerable.Range(1, 4)
            .Select(number => $"```mermaid\nflowchart LR\nA{number}-->B{number}\n```"));
        using var document = JsonDocument.Parse(JsonSerializer.Serialize(new
        {
            answer = "Answer [1]",
            attribution = new { question = "q", model = "m", method = "Semantic", repository_scope = "repo" },
            sources = new[] { new { repository = "repo", path = "diagram.md", start_line = 1, end_line = 12, excerpt } },
            warnings = Array.Empty<string>(),
            evidence_numbers = Array.Empty<int>(),
            incomplete_source_numbers = Array.Empty<int>(),
            details = new { },
            timings = new { }
        }));

        var source = Assert.Single(PresentationContract.Answer(document.RootElement).Sources);

        Assert.Contains("preview limit reached", source.Header);
        Assert.Equal(3, source.MermaidDiagrams.Count);
    }

    [Fact]
    public void PngValidatorRejectsOversizedDimensionsBeforeDecode()
    {
        var png = Convert.FromHexString(
            "89504E470D0A1A0A0000000D494844520000080100000001080000000080BD7A10" +
            "0000000A49444154789C63A8070000810080D394534A0000000049454E44AE426082");

        var error = Assert.Throws<InvalidDataException>(() => MermaidPngValidator.Validate(png));
        Assert.Contains("dimensions", error.Message);
    }

    [Fact]
    public void PngValidatorAcceptsBoundedDimensionsAndRejectsNonPng()
    {
        var bounded = ValidPng();

        Assert.Equal((1, 1), MermaidPngValidator.Validate(bounded));
        Assert.Throws<InvalidDataException>(() => MermaidPngValidator.Validate(Encoding.UTF8.GetBytes("not png")));
    }

    [Fact]
    public void PngValidatorRejectsTruncationMissingDataAndInvalidCrc()
    {
        var valid = ValidPng();
        var badCrc = (byte[])valid.Clone();
        badCrc[29] ^= 1;
        var missingData = valid[..33].Concat(valid[^12..]).ToArray();

        foreach (var invalid in new[] { valid[..24], valid[..^12], missingData, badCrc })
            Assert.Throws<InvalidDataException>(() => MermaidPngValidator.Validate(invalid));
    }

    [Fact]
    public void PngValidatorRejectsInvalidHeaderFormat()
    {
        var png = Convert.FromHexString(
            "89504E470D0A1A0A0000000D49484452000000010000000103000000004DAEAA44" +
            "0000000A49444154789C63A8070000810080D394534A0000000049454E44AE426082");
        Assert.Throws<InvalidDataException>(() => MermaidPngValidator.Validate(png));
    }

    [Fact]
    public async Task CancelledOldPreviewCannotPublishALateRendererResult()
    {
        var renderer = new DelayedRenderer();
        using var cancellation = new CancellationTokenSource();
        using var preview = new MermaidDiagramViewModel("flowchart LR", renderer);
        var render = preview.RenderAsync(action =>
        {
            action();
            return Task.CompletedTask;
        }, cancellation.Token);

        await renderer.Started.Task;
        cancellation.Cancel();
        preview.Dispose();
        renderer.Completion.SetResult(new MermaidPreviewResult([1, 2, 3], "ready"));
        await render;

        Assert.Null(preview.PreviewImage);
        Assert.Equal("Preview pending.", preview.PreviewStatus);
    }

    [Fact]
    public void RendererIsUnavailableWithoutApi()
    {
        Assert.False(new MermaidPreviewRenderer().IsSupported);
    }

    [Fact]
    public void PreviewStatusExplainsTheUnavailableBoundary()
    {
        using var preview = new MermaidDiagramViewModel("flowchart LR");
        Assert.Contains("unavailable", preview.PreviewStatus, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("Source", preview.PreviewStatus, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public void SourceUiRetainsSelectableExcerptAndUsesStaticImagePreview()
    {
        var document = System.Xml.Linq.XDocument.Load(
            Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        var sources = Assert.Single(document.Descendants(ui + "ItemsControl"),
            element => (string?)element.Attribute("ItemsSource") == "{Binding Sources}");

        Assert.Contains(sources.Descendants(ui + "SelectableTextBlock"),
            element => (string?)element.Attribute("Text") == "{Binding Excerpt}");
        Assert.Contains(sources.Descendants(ui + "Image"),
            element => (string?)element.Attribute("IsHitTestVisible") == "False");
    }

    [Fact]
    public void FailedPreviewExposesARetryActionWithinItsSource()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        var sources = Assert.Single(document.Descendants(ui + "ItemsControl"),
            element => (string?)element.Attribute("ItemsSource") == "{Binding Sources}");

        Assert.Contains(sources.Descendants(ui + "Button"), element =>
            (string?)element.Attribute("Content") == "Retry preview" &&
            (string?)element.Attribute("Command") == "{Binding RetryCommand}" &&
            (string?)element.Attribute("IsVisible") == "{Binding ShowRetry}");
        Assert.NotNull(typeof(MermaidDiagramViewModel).GetProperty("RetryCommand"));
    }

    internal static byte[] ValidPng() => Convert.FromHexString(
        "89504E470D0A1A0A0000000D49484452000000010000000108000000003A7E9B55" +
        "0000000A49444154789C63A8070000810080D394534A0000000049454E44AE426082");

    private static Task Dispatch(Action action)
    {
        action();
        return Task.CompletedTask;
    }

    private sealed class RetryRenderer : IMermaidPreviewRenderer
    {
        public bool IsSupported => true;
        public int Calls { get; private set; }
        public TaskCompletionSource RetryStarted { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource<MermaidPreviewResult> RetryResult { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);

        public Task<MermaidPreviewResult> RenderAsync(string source, CancellationToken cancellationToken)
        {
            Calls++;
            if (Calls == 1)
                return Task.FromResult(new MermaidPreviewResult(null, "Preview unavailable."));
            RetryStarted.TrySetResult();
            return RetryResult.Task;
        }
    }

    private sealed class DelayedRenderer : IMermaidPreviewRenderer
    {
        public bool IsSupported => true;
        public TaskCompletionSource Started { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource<MermaidPreviewResult> Completion { get; } =
            new(TaskCreationOptions.RunContinuationsAsynchronously);

        public async Task<MermaidPreviewResult> RenderAsync(
            string source, CancellationToken cancellationToken)
        {
            Started.SetResult();
            return await Completion.Task;
        }
    }

    private sealed class UnavailableRenderer : IMermaidPreviewRenderer
    {
        public bool IsSupported => true;
        public string? Source { get; private set; }

        public Task<MermaidPreviewResult> RenderAsync(string source, CancellationToken cancellationToken)
        {
            Source = source;
            return Task.FromResult(new MermaidPreviewResult(null, "Preview unavailable."));
        }
    }
}
