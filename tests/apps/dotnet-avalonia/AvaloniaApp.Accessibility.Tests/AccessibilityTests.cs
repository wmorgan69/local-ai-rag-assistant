using System.ComponentModel;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Automation.Peers;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Headless;
using Avalonia.Headless.XUnit;
using Avalonia.Input;
using Avalonia.Threading;
using Avalonia.VisualTree;
using AvaloniaApp;
using AvaloniaApp.ViewModels;
using AvaloniaApp.Views;
using Xunit;

[assembly: AvaloniaTestApplication(typeof(AvaloniaApp.Accessibility.Tests.TestApp))]

namespace AvaloniaApp.Accessibility.Tests;

public static class TestApp
{
    public static AppBuilder BuildAvaloniaApp() =>
        AppBuilder.Configure<App>().UseHeadless(new AvaloniaHeadlessPlatformOptions());
}

public sealed class AccessibilityTests
{
    [AvaloniaFact]
    public async Task FailedDiagramCanRetryAndDisplaySuccessfulImage()
    {
        var renderer = new RetryPreviewRenderer();
        using var preview = new MermaidDiagramViewModel("flowchart LR", renderer);
        await preview.RenderAsync(Dispatch, CancellationToken.None);
        Assert.True(preview.ShowRetry);
        Assert.Null(preview.PreviewImage);

        await preview.RetryAsync();

        Assert.Equal(2, renderer.Calls);
        Assert.False(preview.ShowRetry);
        Assert.NotNull(preview.PreviewImage);
        Assert.Equal("Static preview ready.", preview.PreviewStatus);
        Assert.Equal("flowchart LR", preview.Source);
    }

    [AvaloniaFact]
    public async Task FailedDiagramRetryIsKeyboardAccessible()
    {
        var renderer = new RetryPreviewRenderer();
        using var preview = new MermaidDiagramViewModel("flowchart LR", renderer);
        await preview.RenderAsync(Dispatch, CancellationToken.None);

        WithWindow(1180, 760, (window, state) =>
        {
            state.HasAnswer = true;
            state.Sources = [new TestSource("Synthetic source", "Source excerpt", [preview])];
            window.DataContext = null;
            window.DataContext = state;
            Dispatcher.UIThread.RunJobs();
            var source = Assert.Single(window.GetVisualDescendants().OfType<Expander>(),
                control => control.Header is TextBlock text && text.Text == "Synthetic source");
            source.IsExpanded = true;
            Dispatcher.UIThread.RunJobs();
            var retry = Assert.Single(window.GetVisualDescendants().OfType<Button>(),
                control => Equals(control.Content, "Retry preview"));

            Assert.Equal("Retry preview", Name(retry));
            var sourceToggle = source.GetVisualDescendants().OfType<ToggleButton>().First();
            Assert.True(sourceToggle.Focus());
            for (var i = 0; i < 10 && window.FocusManager?.GetFocusedElement() != retry; i++)
                window.KeyPressQwerty(PhysicalKey.Tab, RawInputModifiers.None);
            Assert.Same(retry, window.FocusManager?.GetFocusedElement());
            window.KeyPressQwerty(PhysicalKey.Space, RawInputModifiers.None);
            window.KeyReleaseQwerty(PhysicalKey.Space, RawInputModifiers.None);
            Dispatcher.UIThread.RunJobs();

            Assert.Equal(2, renderer.Calls);
            Assert.False(preview.ShowRetry);
            Assert.NotNull(preview.PreviewImage);
        });
    }

    [AvaloniaTheory]
    [InlineData(1180, 760)]
    [InlineData(390, 844)]
    [InlineData(320, 700)]
    public void SidebarModelActionAndSearchHelpAreReachableAndFit(double width, double height)
    {
        WithWindow(width, height, (window, _) =>
        {
            var row = window.FindControl<Grid>("ModelControls")!;
            var model = window.FindControl<ComboBox>("ModelSelector")!;
            var load = window.FindControl<Button>("ModelLoadButton")!;
            var help = window.FindControl<Expander>("SearchGuidance")!;
            var modelHelp = window.FindControl<Expander>("ModelGuidance")!;
            Assert.NotNull(row);
            Assert.NotNull(model);
            Assert.NotNull(load);
            Assert.NotNull(help);
            Assert.Equal("Load model", Name(load));
            Assert.Equal("Load model", load.Content);
            Assert.True(model.Bounds.Right <= load.Bounds.Left + 1);
            Assert.True(load.Bounds.Right <= row.Bounds.Width + 1);
            Assert.False(help.IsExpanded);
            var toggle = Assert.Single(help.GetVisualDescendants().OfType<ToggleButton>());
            var modelToggle = Assert.Single(modelHelp.GetVisualDescendants().OfType<ToggleButton>());
            Assert.True(model.Focus());
            var tabOrder = new List<IInputElement?>();
            for (var i = 0; i < 10; i++)
            {
                window.KeyPressQwerty(PhysicalKey.Tab, RawInputModifiers.None);
                tabOrder.Add(window.FocusManager?.GetFocusedElement());
            }
            Assert.Contains(load, tabOrder);
            Assert.Contains(toggle, tabOrder);
            Assert.Contains(modelToggle, tabOrder);
            Assert.True(tabOrder.IndexOf(load) < tabOrder.IndexOf(toggle));
            Assert.True(modelToggle.Focus());
            window.KeyPressQwerty(PhysicalKey.Space, RawInputModifiers.None);
            window.KeyReleaseQwerty(PhysicalKey.Space, RawInputModifiers.None);
            Dispatcher.UIThread.RunJobs();
            Assert.True(modelHelp.IsExpanded);
            Assert.True(toggle.Focus());
            window.KeyPressQwerty(PhysicalKey.Space, RawInputModifiers.None);
            window.KeyReleaseQwerty(PhysicalKey.Space, RawInputModifiers.None);
            Dispatcher.UIThread.RunJobs();
            Assert.True(help.IsExpanded);
        });
    }

    [AvaloniaTheory]
    [InlineData(1180, 760)]
    [InlineData(390, 844)]
    public void QuestionAndSelectorsExposeAccessibleNamesAndReachableFocus(double width, double height)
    {
        WithWindow(width, height, (window, state) =>
        {
            var menu = window.FindControl<Button>("AppMenuButton")!;
            var question = window.FindControl<TextBox>("QuestionInput")!;
            var ask = window.FindControl<Button>("AskButton")!;
            var selectors = window.GetVisualDescendants().OfType<ComboBox>()
                .ToDictionary(control => AutomationProperties.GetName(control)
                    ?? throw new InvalidOperationException("Selector has no accessible name."));

            Assert.Equal("Application menu", Name(menu));
            Assert.Equal("Repository scope", Name(selectors["Repository scope"]));
            Assert.Equal("Answer model", Name(selectors["Answer model"]));
            Assert.Equal("Search method", Name(selectors["Search method"]));
            Assert.Equal("Question", Name(question));
            Assert.Equal("Ask", Name(ask));

            Assert.True(menu.Focus());
            var focusOrder = new List<IInputElement?>();
            for (var i = 0; i < 20; i++)
            {
                window.KeyPressQwerty(PhysicalKey.Tab, RawInputModifiers.None);
                focusOrder.Add(window.FocusManager?.GetFocusedElement());
            }

            var observed = string.Join(" > ", focusOrder.Select(element =>
                element is Control control
                    ? $"{control.GetType().Name}({control.Name},{Name(control)})"
                    : "<none>"));
            var repository = focusOrder.IndexOf(selectors["Repository scope"]);
            var model = focusOrder.IndexOf(selectors["Answer model"]);
            var search = focusOrder.IndexOf(selectors["Search method"]);
            var questionIndex = focusOrder.IndexOf(question);
            var askIndex = focusOrder.IndexOf(ask);
            Assert.True(repository >= 0 && repository < model, "Repository must precede model.");
            Assert.True(model < search && search < questionIndex, "Search must precede question.");
            Assert.True(questionIndex >= 0 && questionIndex < askIndex,
                $"Question must precede Ask. Focus order: {observed}; " +
                $"Ask enabled: {ask.IsEnabled}, effective: {ask.IsEffectivelyEnabled}, visible: {ask.IsVisible}.");

            state.AskButtonText = "Stop";
            Dispatcher.UIThread.RunJobs();
            Assert.Equal("Stop", Name(ask));
        });
    }

    [AvaloniaTheory]
    [InlineData(1180, 760, 0, 1)]
    [InlineData(620, 700, 1, 0)]
    [InlineData(390, 844, 1, 0)]
    [InlineData(320, 700, 1, 0)]
    public void DesktopLayoutKeepsQuestionAndActionWithinTheAvailableWidth(
        double width, double height, int mainRow, int mainColumn)
    {
        WithWindow(width, height, (window, _) =>
        {
            var content = window.FindControl<Grid>("ContentGrid")!;
            var main = window.FindControl<Border>("MainPanel")!;
            var form = window.FindControl<Grid>("QuestionGrid")!;
            var question = window.FindControl<TextBox>("QuestionInput")!;
            var ask = window.FindControl<Button>("AskButton")!;

            Assert.Equal(mainRow, Grid.GetRow(main));
            Assert.Equal(mainColumn, Grid.GetColumn(main));
            Assert.True(content.Bounds.Width > 0 && main.Bounds.Width > 0 && form.Bounds.Width > 0);
            Assert.True(main.Bounds.Right <= content.Bounds.Width + 1);
            Assert.True(question.Bounds.Right <= form.Bounds.Width + 1);
            Assert.True(ask.Bounds.Right <= form.Bounds.Width + 1);
            if (mainRow == 1)
                Assert.True(question.Bounds.Bottom <= ask.Bounds.Top + 1);
            else
                Assert.True(question.Bounds.Right <= ask.Bounds.Left + 1);
        });
    }

    [AvaloniaTheory]
    [InlineData(1180, 760)]
    [InlineData(390, 844)]
    public void AnswerProgressAndFormattedResultRemainInTheMainPanel(double width, double height)
    {
        WithWindow(width, height, (window, state) =>
        {
            state.HasAnswer = true;
            state.ShowAnswerProgress = true;
            window.DataContext = null;
            window.DataContext = state;
            Dispatcher.UIThread.RunJobs();
            var progress = window.FindControl<SelectableTextBlock>("AnswerProgressText");
            var answer = window.FindControl<SafeAnswerText>("AnswerBody");
            Assert.NotNull(progress);
            Assert.NotNull(answer);
            Assert.True(progress.IsEffectivelyVisible);
            Assert.Contains("Model response", progress.Text);
            Assert.True(answer.IsEffectivelyVisible);
            Assert.NotEmpty(answer.Inlines!);
            Assert.True(answer.Bounds.Width <= window.FindControl<Border>("MainPanel")!.Bounds.Width);
        });
    }

    private static string? Name(Control control) =>
        ControlAutomationPeer.CreatePeerForElement(control)?.GetName();

    private static Task Dispatch(Action action)
    {
        action();
        return Task.CompletedTask;
    }

    private sealed class RetryPreviewRenderer : IMermaidPreviewRenderer
    {
        public bool IsSupported => true;
        public int Calls { get; private set; }

        public Task<MermaidPreviewResult> RenderAsync(string source, CancellationToken cancellationToken)
        {
            Calls++;
            var png = Calls == 1 ? null : Convert.FromHexString(
                "89504E470D0A1A0A0000000D49484452000000010000000108000000003A7E9B55" +
                "0000000A49444154789C63A8070000810080D394534A0000000049454E44AE426082");
            return Task.FromResult(new MermaidPreviewResult(
                png, png is null ? "Preview unavailable." : "Static preview ready."));
        }
    }

    private static void WithWindow(double width, double height, Action<MainWindow, TestState> action)
    {
        var oldToken = Environment.GetEnvironmentVariable("RAG_API_TOKEN_FILE");
        MainWindow? window = null;
        try
        {
            Environment.SetEnvironmentVariable("RAG_API_TOKEN_FILE", null);
            window = new MainWindow { Width = width, Height = height };
            (window.DataContext as IDisposable)?.Dispose();
            var state = new TestState();
            window.DataContext = state;
            window.Show();
            Dispatcher.UIThread.RunJobs();
            action(window, state);
        }
        finally
        {
            window?.Close();
            Environment.SetEnvironmentVariable("RAG_API_TOKEN_FILE", oldToken);
        }
    }

    public sealed class TestState : INotifyPropertyChanged
    {
        private string _askButtonText = "Ask";

        public TestState()
        {
            SelectedRepository = Repositories[0];
            SelectedModel = Models[0];
        }

        public event PropertyChangedEventHandler? PropertyChanged;
        public string ConnectionStatus => "Synthetic connection";
        public bool ShowHeaderDetails => false;
        public bool ShowOtherUncertainty => false;
        public bool CanSelectRepository => true;
        public TestRepository[] Repositories { get; } =
            [new("Synthetic repository"), new("Another repository")];
        public TestRepository SelectedRepository { get; set; }
        public TestModel[] Models { get; } = [new()];
        public TestModel SelectedModel { get; set; }
        public string[] SearchMethods => ["Semantic", "Hybrid"];
        public string SearchMethod { get; set; } = "Semantic";
        public TestIndexPanel IndexPanel { get; } = new();
        public bool CanLoadModel => true;
        public bool CanBuildIndex => true;
        public bool CanCancelModel => false;
        public bool HasOperationStatus => false;
        public bool HasAnswer { get; set; }
        public TestSource[] Sources { get; set; } = [];
        public bool ShowAnswerProgress { get; set; }
        public string AnswerProgress => "Answering question · Model response · 2.7s";
        public string AnswerText => "A **synthetic** answer [1].";
        public bool ShowQuestionForm => true;
        public bool CanEditQuestion => true;
        public bool CanAsk => true;
        public bool ShowSendIcon => true;
        public bool ShowStopIcon => false;
        public RelayCommand AskCommand { get; } = new(() => { });
        public RelayCommand LoadModelCommand { get; } = new(() => { });
        public RelayCommand RecheckModelCommand { get; } = new(() => { });
        public RelayCommand BuildIndexCommand { get; } = new(() => { });
        public string AskButtonText
        {
            get => _askButtonText;
            set
            {
                _askButtonText = value;
                PropertyChanged?.Invoke(this, new PropertyChangedEventArgs(nameof(AskButtonText)));
            }
        }
    }

    public sealed record TestRepository(string Label)
    {
        public bool HasSkippedFiles => false;
        public string ReadinessLabel => "Ready";
    }

    public sealed record TestSource(
        string Header, string Excerpt, IReadOnlyList<MermaidDiagramViewModel> MermaidDiagrams);

    public sealed class TestModel
    {
        public string Name => "Synthetic model";
        public bool Installed => true;
        public string InstalledLabel => "Installed";
    }

    public sealed class TestIndexPanel
    {
        public bool ShowMainStatus => false;
        public bool ShowSidebarStatus => false;
        public bool ShowCancel => false;
    }
}
