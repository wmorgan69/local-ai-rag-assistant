using System.Text;
using System.Windows.Input;
using Avalonia.Media.Imaging;
using AvaloniaApp.Api;

namespace AvaloniaApp.ViewModels;

internal static class MermaidFenceExtractor
{
    public static IReadOnlyList<string> Extract(string excerpt, int maximum = 3)
    {
        if (maximum <= 0 || string.IsNullOrEmpty(excerpt))
            return [];

        var diagrams = new List<string>();
        var lines = new List<string>();
        char fenceCharacter = '\0';
        var fenceLength = 0;
        var currentFenceIsMermaid = false;
        using var reader = new StringReader(excerpt);
        while (reader.ReadLine() is { } line)
        {
            if (fenceCharacter == '\0')
            {
                if (!TryReadOpeningFence(line, out var character, out var length, out var isMermaid))
                    continue;

                fenceCharacter = character;
                fenceLength = length;
                currentFenceIsMermaid = isMermaid;
                lines.Clear();
                continue;
            }

            if (IsClosingFence(line, fenceCharacter, fenceLength))
            {
                if (currentFenceIsMermaid && lines.Any(line => !string.IsNullOrWhiteSpace(line)))
                {
                    diagrams.Add(string.Join("\n", lines));
                    if (diagrams.Count == maximum)
                        break;
                }

                fenceCharacter = '\0';
                fenceLength = 0;
                currentFenceIsMermaid = false;
                lines.Clear();
            }
            else
            {
                lines.Add(line);
            }
        }

        return diagrams;
    }

    private static bool TryReadOpeningFence(
        string line, out char character, out int length, out bool isMermaid)
    {
        character = '\0';
        length = 0;
        isMermaid = false;
        var start = 0;
        while (start < line.Length && start < 3 && line[start] == ' ')
            start++;
        if (start >= line.Length || line[start] is not ('`' or '~'))
            return false;

        character = line[start];
        var end = start;
        while (end < line.Length && line[end] == character)
            end++;
        length = end - start;
        if (length < 3)
            return false;

        var info = line[end..].Trim();
        if (info.Length == 0)
            return true;
        if (character == '`' && info.Contains('`'))
            return true;

        var languageEnd = info.IndexOfAny([' ', '\t']);
        var language = languageEnd < 0 ? info : info[..languageEnd];
        isMermaid = language.Equals("mermaid", StringComparison.OrdinalIgnoreCase);
        return true;
    }

    private static bool IsClosingFence(string line, char character, int minimumLength)
    {
        var start = 0;
        while (start < line.Length && start < 3 && line[start] == ' ')
            start++;
        if (start >= line.Length || line[start] != character)
            return false;

        var end = start;
        while (end < line.Length && line[end] == character)
            end++;
        return end - start >= minimumLength && string.IsNullOrWhiteSpace(line[end..]);
    }
}

internal sealed record MermaidPreviewResult(byte[]? Png, string Message)
{
    public bool Succeeded => Png is not null;
}

internal interface IMermaidPreviewRenderer
{
    bool IsSupported { get; }
    Task<MermaidPreviewResult> RenderAsync(string source, CancellationToken cancellationToken);
}

internal static class MermaidBitmapDecoder
{
    private static readonly SemaphoreSlim DecodeGate = new(1, 1);
    private static readonly TimeSpan DecodeTimeout = TimeSpan.FromSeconds(2);

    public static async Task<Bitmap> DecodeAsync(byte[] png, CancellationToken cancellationToken)
    {
        await DecodeGate.WaitAsync(cancellationToken);
        var releaseGate = true;
        try
        {
            var decoding = Task.Run(() =>
            {
                using var stream = new MemoryStream(png, writable: false);
                return new Bitmap(stream);
            });
            try
            {
                return await decoding.WaitAsync(DecodeTimeout, cancellationToken);
            }
            catch (Exception exception) when (
                exception is TimeoutException or OperationCanceledException)
            {
                releaseGate = false;
                _ = decoding.ContinueWith(static task =>
                {
                    if (task.IsCompletedSuccessfully)
                        task.Result.Dispose();
                    else if (task.IsFaulted)
                        _ = task.Exception;
                    DecodeGate.Release();
                }, CancellationToken.None, TaskContinuationOptions.ExecuteSynchronously, TaskScheduler.Default);
                throw;
            }
        }
        finally
        {
            if (releaseGate)
                DecodeGate.Release();
        }
    }
}

internal sealed class MermaidPreviewRenderer : IMermaidPreviewRenderer
{
    private static readonly SemaphoreSlim RenderGate = new(1, 1);
    private static readonly UTF8Encoding StrictUtf8 = new(false, true);
    internal const int MaximumSourceBytes = 4096;
    private readonly RagApiClient? _api;

    public MermaidPreviewRenderer(RagApiClient? api = null) => _api = api;
    public bool IsSupported => _api is not null;

    public async Task<MermaidPreviewResult> RenderAsync(
        string source, CancellationToken cancellationToken)
    {
        var api = _api;
        if (api is null)
            return Unavailable("The isolated Mermaid preview is unavailable. Source is shown below.");

        int sourceBytes;
        try
        {
            sourceBytes = StrictUtf8.GetByteCount(source);
        }
        catch (EncoderFallbackException)
        {
            return Unavailable("The Mermaid source could not be encoded safely. Source is shown below.");
        }
        if (sourceBytes == 0 || sourceBytes > MaximumSourceBytes)
            return Unavailable("The Mermaid source exceeds the 4096-byte preview limit. Source is shown below.");

        await RenderGate.WaitAsync(cancellationToken);
        try
        {
            try
            {
                var png = await api.RenderMermaidAsync(source, cancellationToken);
                return new MermaidPreviewResult(png,
                    "Static preview ready. Renderer output is not interactive; source is shown below.");
            }
            catch (RagApiException)
            {
                return Unavailable("The isolated Mermaid preview is unavailable. Source is shown below.");
            }
        }
        finally
        {
            RenderGate.Release();
        }
    }

    private static MermaidPreviewResult Unavailable(string message) => new(null, message);
}

public sealed class MermaidDiagramViewModel : BaseViewModel, IDisposable
{
    private readonly IMermaidPreviewRenderer _renderer;
    private Bitmap? _previewImage;
    private string _previewStatus;
    private readonly RelayCommand _retryCommand;
    private Func<Action, Task>? _dispatch;
    private CancellationToken _cancellationToken;
    private bool _showRetry;
    private bool _isRendering;
    private bool _disposed;

    internal MermaidDiagramViewModel(string source, IMermaidPreviewRenderer? renderer = null)
    {
        Source = source;
        _renderer = renderer ?? new MermaidPreviewRenderer();
        _previewStatus = _renderer.IsSupported
            ? "Preview pending."
            : "Mermaid preview unavailable; the isolated renderer is not verified. Source is shown below.";
        _retryCommand = new RelayCommand(RetryAsync, () => CanRetry);
    }

    public string Source { get; }
    public Bitmap? PreviewImage { get => _previewImage; private set => SetProperty(ref _previewImage, value); }
    public string PreviewStatus { get => _previewStatus; private set => SetProperty(ref _previewStatus, value); }
    public bool IsAvailable => PreviewImage is not null;
    public bool ShowRetry => _showRetry && !_disposed && !_cancellationToken.IsCancellationRequested;
    public bool CanRetry => ShowRetry && !_isRendering;
    public ICommand RetryCommand => _retryCommand;

    internal Task RetryAsync() => CanRetry && _dispatch is not null
        ? RenderAsync(_dispatch, _cancellationToken)
        : Task.CompletedTask;

    internal async Task RenderAsync(
        Func<Action, Task> dispatch, CancellationToken cancellationToken)
    {
        if (_disposed || !_renderer.IsSupported || _isRendering || cancellationToken.IsCancellationRequested)
            return;

        _dispatch = dispatch;
        _cancellationToken = cancellationToken;
        _isRendering = true;
        _retryCommand.RaiseCanExecuteChanged();
        if (_showRetry)
            PreviewStatus = "Rendering Mermaid preview...";
        Bitmap? decodedImage = null;
        var published = false;
        try
        {
            var result = await _renderer.RenderAsync(Source, cancellationToken);
            if (!result.Succeeded)
            {
                await dispatch(() =>
                {
                    if (!_disposed && !cancellationToken.IsCancellationRequested)
                    {
                        PreviewStatus = result.Message;
                        SetRetryVisible(true);
                    }
                });
                return;
            }

            decodedImage = await MermaidBitmapDecoder.DecodeAsync(result.Png!, cancellationToken);
            var image = decodedImage;
            await dispatch(() =>
            {
                if (_disposed || cancellationToken.IsCancellationRequested)
                    return;

                var previousImage = PreviewImage;
                PreviewImage = image;
                OnPropertyChanged(nameof(IsAvailable));
                PreviewStatus = result.Message;
                SetRetryVisible(false);
                previousImage?.Dispose();
                published = true;
            });
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
        }
        catch (Exception exception) when (exception is not OutOfMemoryException)
        {
            await dispatch(() =>
            {
                if (!_disposed && !cancellationToken.IsCancellationRequested)
                {
                    PreviewStatus = "The isolated renderer returned an invalid or slow image. Source is shown below.";
                    SetRetryVisible(true);
                }
            });
        }
        finally
        {
            if (!published)
                decodedImage?.Dispose();
            await dispatch(() =>
            {
                _isRendering = false;
                _retryCommand.RaiseCanExecuteChanged();
            });
        }
    }

    private void SetRetryVisible(bool visible)
    {
        _showRetry = visible;
        OnPropertyChanged(nameof(ShowRetry));
        _retryCommand.RaiseCanExecuteChanged();
    }

    public void Dispose()
    {
        if (_disposed)
            return;

        _disposed = true;
        PreviewImage?.Dispose();
        PreviewImage = null;
        OnPropertyChanged(nameof(IsAvailable));
        OnPropertyChanged(nameof(ShowRetry));
        _retryCommand.RaiseCanExecuteChanged();
    }
}
