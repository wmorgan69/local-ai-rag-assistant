using AvaloniaApp.ViewModels;

namespace AvaloniaApp.Tests;

public sealed class MermaidFailClosedTests
{
    [Theory]
    [InlineData("flowchart LR\nA-->B")]
    [InlineData("%%{init: {\"securityLevel\":\"loose\"}}%%\ngraph TD\nA-->B")]
    [InlineData("")]
    public async Task DisabledRendererReturnsUnavailableWithoutImage(string source)
    {
        var renderer = new MermaidPreviewRenderer();

        var result = await renderer.RenderAsync(source, CancellationToken.None);

        Assert.False(renderer.IsSupported);
        Assert.Null(result.Png);
        Assert.Contains("unavailable", result.Message, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("Source", result.Message, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task UnsupportedViewModelPreservesSourceAndDoesNotInvokeRenderer()
    {
        const string source = "flowchart LR\nA-->B";
        var renderer = new UnsupportedRenderer();
        using var preview = new MermaidDiagramViewModel(source, renderer);

        await preview.RenderAsync(_ => throw new InvalidOperationException("Unexpected dispatch"),
            CancellationToken.None);

        Assert.False(renderer.Called);
        Assert.Equal(source, preview.Source);
        Assert.Null(preview.PreviewImage);
        Assert.False(preview.IsAvailable);
        Assert.Contains("unavailable", preview.PreviewStatus, StringComparison.OrdinalIgnoreCase);
    }

    private sealed class UnsupportedRenderer : IMermaidPreviewRenderer
    {
        public bool IsSupported => false;
        public bool Called { get; private set; }

        public Task<MermaidPreviewResult> RenderAsync(string source, CancellationToken cancellationToken)
        {
            Called = true;
            throw new InvalidOperationException("Unsupported renderer was invoked.");
        }
    }
}
