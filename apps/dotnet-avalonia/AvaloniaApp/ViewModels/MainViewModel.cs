using System.Collections.ObjectModel;
using System.Text.Json;
using System.Windows.Input;
using Avalonia.Threading;
using AvaloniaApp.Api;

namespace AvaloniaApp.ViewModels;

public sealed class MainViewModel : BaseViewModel, IDisposable
{
    private RagApiClient _api;
    private readonly Func<(RagApiClient? Api, string? Error)> _clientFactory;
    private readonly CancellationTokenSource _shutdown = new();
    private readonly SemaphoreSlim _refreshGate = new(1, 1);
    private readonly SemaphoreSlim _connectionGate = new(1, 1);
    private readonly Func<Action, Task> _dispatch;
    private readonly Action<Action> _post;
    private readonly Func<CancellationToken, Task> _pollDelay;
    private CancellationTokenSource? _previewCancellation;
    private string _question = "";
    private string _connectionStatus = "Local / disconnected";
    private string _indexStatus = "Checking";
    private string _modelStatus = "Checking";
    private string _askAvailability = "Checking API readiness";
    private string _answerText = "";
    private string _answerWarning = "";
    private string _capturedContext = "";
    private string _answerDetails = "";
    private string _answerProgress = "";
    private string _agentActivity = "";
    private string _agentActivityNotice = "";
    private string _answerTimings = "";
    private string _askButtonText = "Ask";
    private string _headerDetails = "";
    private bool _busy;
    private bool _hasAnswer;
    private bool _answerBusy;
    private bool _stopRequested;
    private bool _indexBuildActive;
    private bool _indexStatusObserved;
    private bool _connected;
    private bool _clientEverConnected;
    private bool _repositorySelectionLost;
    private bool _pollStarted;
    private readonly HashSet<string> _autoIndexAttempted = new(StringComparer.Ordinal);
    private string? _answerJobId;
    private string? _activeJobId;
    private string _operationStatus = "";
    private string _capturedQuestion = "";
    private string _capturedModel = "";
    private string _capturedMethod = "";
    private string _capturedScope = "";
    private string? _answerScopeId;
    private string? _answerGeneration;
    private string? _pendingScopeId;
    private string? _pendingGeneration;
    private string? _answerSnapshot;
    private string? _pendingSnapshot;
    private string _resultWarning = "";
    private string _attemptWarning = "";
    private string _cancelWarning = "";
    private bool _submissionUncertain;
    private string? _uncertainOperation;
    private IndexOperation? _indexOperation;
    private IndexPresentation _indexPanel = IndexPresentation.Create(null, null, false, false);

    public ObservableCollection<RepositoryItem> Repositories { get; } = [];
    public ObservableCollection<ModelItem> Models { get; } = [];
    public ObservableCollection<string> SearchMethods { get; } =
        ["Semantic", "Keyword", "Hybrid", "Iterative", "Agent (experimental)"];
    public ObservableCollection<SourceItem> Sources { get; } = [];

    public RepositoryItem? SelectedRepository
    {
        get => _selectedRepository;
        set
        {
            SetProperty(ref _selectedRepository, value);
            if (value is not null) _repositorySelectionLost = false;
            OnPropertyChanged(nameof(CanSelectRepository));
            UpdateReadiness();
        }
    }
    private RepositoryItem? _selectedRepository;
    public ModelItem? SelectedModel { get => _selectedModel; set { SetProperty(ref _selectedModel, value); UpdateReadiness(); } }
    private ModelItem? _selectedModel;
    public string SearchMethod
    {
        get => _searchMethod;
        set
        {
            if (_searchMethod == value) return;
            SetProperty(ref _searchMethod, value);
            OnPropertyChanged(nameof(SearchMethodSelection));
            OnPropertyChanged(nameof(IsAgentSelected));
        }
    }
    private string _searchMethod = "Semantic";
    public string SearchMethodSelection
    {
        get => SearchMethod == "Agent" ? "Agent (experimental)" : SearchMethod;
        set => SearchMethod = value == "Agent (experimental)" ? "Agent" : value;
    }
    public bool IsAgentSelected => SearchMethod == "Agent";

    public string Question { get => _question; set { SetProperty(ref _question, value); RaiseCommands(); } }
    public string ConnectionStatus { get => _connectionStatus; set => SetProperty(ref _connectionStatus, value); }
    public string IndexStatus { get => _indexStatus; set => SetProperty(ref _indexStatus, value); }
    public string ModelStatus { get => _modelStatus; set => SetProperty(ref _modelStatus, value); }
    public string AskAvailability { get => _askAvailability; set => SetProperty(ref _askAvailability, value); }
    public string AnswerText { get => _answerText; set => SetProperty(ref _answerText, value); }
    public string AnswerWarning { get => _answerWarning; set => SetProperty(ref _answerWarning, value); }
    public string CapturedContext { get => _capturedContext; set => SetProperty(ref _capturedContext, value); }
    public string AnswerDetails { get => _answerDetails; set => SetProperty(ref _answerDetails, value); }
    public string AnswerProgress { get => _answerProgress; set => SetProperty(ref _answerProgress, value); }
    public string AgentActivity
    {
        get => _agentActivity;
        set
        {
            if (_agentActivity == value) return;
            SetProperty(ref _agentActivity, value);
            OnPropertyChanged(nameof(HasAgentActivity));
            OnPropertyChanged(nameof(ShowAgentActivity));
        }
    }
    public string AgentActivityNotice
    {
        get => _agentActivityNotice;
        set
        {
            if (_agentActivityNotice == value) return;
            SetProperty(ref _agentActivityNotice, value);
            OnPropertyChanged(nameof(HasAgentActivityNotice));
            OnPropertyChanged(nameof(ShowAgentActivity));
        }
    }
    public bool HasAgentActivity => !string.IsNullOrWhiteSpace(AgentActivity);
    public bool HasAgentActivityNotice => !string.IsNullOrWhiteSpace(AgentActivityNotice);
    public bool ShowAgentActivity => HasAgentActivity || HasAgentActivityNotice;
    public string AnswerTimings { get => _answerTimings; set => SetProperty(ref _answerTimings, value); }
    public bool ShowAnswerProgress => _answerBusy;
    public string AskButtonText { get => _askButtonText; set => SetProperty(ref _askButtonText, value); }
    public bool ShowStopIcon => _answerBusy;
    public bool ShowSendIcon => !_answerBusy;
    public string HeaderDetails
    {
        get => _headerDetails;
        private set
        {
            SetProperty(ref _headerDetails, value);
            OnPropertyChanged(nameof(ShowHeaderDetails));
        }
    }
    public bool ShowHeaderDetails => !string.IsNullOrEmpty(HeaderDetails);
    public string OperationStatus
    {
        get => _operationStatus;
        set
        {
            SetProperty(ref _operationStatus, value);
            OnPropertyChanged(nameof(HasOperationStatus));
        }
    }
    public bool HasOperationStatus => !string.IsNullOrWhiteSpace(OperationStatus);
    public bool CanSelectRepository => Repositories.Count > 1 ||
        (Repositories.Count == 1 && SelectedRepository is null);
    public bool HasAnswer { get => _hasAnswer; set => SetProperty(ref _hasAnswer, value); }
    public IndexPresentation IndexPanel { get => _indexPanel; private set => SetProperty(ref _indexPanel, value); }
    public bool ShowQuestionForm => !IndexPanel.ShowMainStatus;
    public bool CanCancelModel => _activeJobId is not null && !_answerBusy && _indexOperation?.Active != true;
    public bool ShowOtherUncertainty => _submissionUncertain && _uncertainOperation != "index";
    public string OtherUncertaintyStatus =>
        $"{(_uncertainOperation == "model" ? "Model load" : "Answer")}: operation outcome is unknown. " +
        "Reconnect cannot resolve it. Check whether it is still running and inspect its effects before restarting the desktop.";
    public bool CanEditQuestion => !_answerBusy;
    public bool CanAsk => _answerBusy || (_connected && !_busy && !_indexBuildActive &&
        !_submissionUncertain && !string.IsNullOrWhiteSpace(Question) && SelectedRepository?.Ready == true &&
        SelectedModel?.Installed == true);
    public bool CanBuildIndex => _connected && !_busy && !_indexBuildActive && !_submissionUncertain &&
        SelectedRepository?.Available == true && SelectedRepository.Id != "all";
    public bool CanLoadModel => _connected && !_busy && !_indexBuildActive && !_submissionUncertain &&
        SelectedModel?.Installed == true;

    public ICommand BuildIndexCommand { get; }
    public ICommand LoadModelCommand { get; }
    public ICommand AskCommand { get; }
    public ICommand ClearAnswerCommand { get; }
    public ICommand RecheckModelCommand { get; }
    public ICommand ReconnectCommand { get; }
    public ICommand CancelOperationCommand { get; }
    public ICommand ConnectionDetailsCommand { get; }
    public ICommand HelpCommand { get; }
    public ICommand AboutCommand { get; }
    public ICommand CloseDetailsCommand { get; }

    public MainViewModel() : this(CreateClient(), null, null, null, true) { }

    internal MainViewModel(
        RagApiClient api, Func<Action, Task> dispatch, Action<Action> post,
        Func<CancellationToken, Task> pollDelay)
        : this((api, null), dispatch, post, pollDelay, false) { }

    internal MainViewModel(
        Func<(RagApiClient? Api, string? Error)> clientFactory, Func<Action, Task> dispatch,
        Action<Action> post, Func<CancellationToken, Task> pollDelay)
        : this(clientFactory(), dispatch, post, pollDelay, false, clientFactory) { }

    private MainViewModel(
        (RagApiClient? Api, string? Error) client, Func<Action, Task>? dispatch,
        Action<Action>? post, Func<CancellationToken, Task>? pollDelay, bool start,
        Func<(RagApiClient? Api, string? Error)>? clientFactory = null)
    {
        _api = client.Api!;
        _clientEverConnected = client.Api?.SessionId is not null;
        _clientFactory = clientFactory ?? CreateClient;
        _dispatch = dispatch ?? (async action => await Dispatcher.UIThread.InvokeAsync(action));
        _post = post ?? (action => Dispatcher.UIThread.Post(action));
        _pollDelay = pollDelay ?? (token => Task.Delay(TimeSpan.FromSeconds(1), token));
        if (client.Error is not null)
        {
            ConnectionStatus = $"Local / {client.Error}";
            AskAvailability = "API unavailable";
        }

        BuildIndexCommand = new RelayCommand(BuildIndexAsync, () => CanBuildIndex);
        LoadModelCommand = new RelayCommand(LoadModelAsync, () => CanLoadModel);
        AskCommand = new RelayCommand(AskAsync, () => CanAsk);
        RecheckModelCommand = new RelayCommand(RecheckModelAsync);
        ReconnectCommand = new RelayCommand(RefreshAsync);
        ConnectionDetailsCommand = new RelayCommand(() => HeaderDetails =
            $"API: {ConnectionStatus}\nRetry checks the local API; it does not reconnect the remote desktop or recover lost jobs.");
        HelpCommand = new RelayCommand(() => HeaderDetails =
            "Select a repository with a current index and an installed model, then enter a question. Inspect the cited sources.");
        AboutCommand = new RelayCommand(() => HeaderDetails =
            "Repository Assistant — a local API client on a shared desktop.");
        CloseDetailsCommand = new RelayCommand(() => HeaderDetails = "");
        CancelOperationCommand = new RelayCommand(CancelOperationAsync);
        ClearAnswerCommand = new RelayCommand(() =>
        {
            CancelMermaidPreviews();
            AnswerText = "";
            AnswerWarning = "";
            _attemptWarning = "";
            _resultWarning = "";
            CapturedContext = "";
            AnswerDetails = "";
            AnswerTimings = "";
            AgentActivity = "";
            AgentActivityNotice = "";
            Sources.Clear();
            HasAnswer = false;
            _answerScopeId = null;
            _answerGeneration = null;
        });
        if (start) _ = RefreshAsync();
    }

    private static (RagApiClient? Api, string? Error) CreateClient()
    {
        try
        {
            var token = CredentialLoader.LoadAvaloniaToken();
            var baseUrl = Environment.GetEnvironmentVariable("RAG_API_URL") ?? "http://api:8000";
            return (new RagApiClient(baseUrl, token), null);
        }
        catch (RagApiException ex)
        {
            return (null, ex.Message);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or System.Security.SecurityException)
        {
            return (null, "The Avalonia API configuration or credential file could not be read.");
        }
    }

    internal async Task RefreshAsync()
    {
        await _connectionGate.WaitAsync();
        try
        {
            if (_shutdown.IsCancellationRequested) return;
            try
            {
                if (_api is null)
                {
                    var client = _clientFactory();
                    _api = client.Api!;
                    if (_api is null)
                        throw new RagApiException(client.Error ?? "API configuration is unavailable.");
                }
                if (_api.SessionId is not null) _clientEverConnected = true;
                await _api.EnsureSessionAsync(_shutdown.Token);
                _clientEverConnected = true;
                await RefreshRepositoryAndModelAsync();
                if (!_pollStarted)
                {
                    _pollStarted = true;
                    _ = PollFreshnessAsync();
                }
            }
            catch (Exception ex)
            {
                if (!_clientEverConnected && _api?.SessionId is null &&
                    ex is RagApiException { Status: 401 or 403 })
                {
                    _api?.Dispose();
                    _api = null!;
                }
                _connected = false;
                ConnectionStatus = $"Local / {SafeMessage(ex)}";
                AskAvailability = "API unavailable";
                UpdateReadiness();
            }
        }
        finally
        {
            _connectionGate.Release();
        }
    }

    private async Task RecheckModelAsync()
    {
        if (_api is null || _busy) return;
        try
        {
            await _api.RecheckModelsAsync(_shutdown.Token);
            await RefreshRepositoryAndModelAsync();
        }
        catch (Exception ex)
        {
            ModelStatus = SafeMessage(ex);
        }
    }

    internal async Task CancelOperationAsync()
    {
        if (_api is null || _activeJobId is null) return;
        var jobId = _activeJobId;
        var isIndex = _indexOperation?.Active == true;
        if (isIndex)
        {
            if (!IndexPanel.ShowCancel) return;
            _indexOperation = _indexOperation! with { CancelRequested = true, Error = null };
            UpdateReadiness();
        }
        try
        {
            await _api.CancelJobAsync(jobId, _shutdown.Token);
            if (_answerBusy && _answerJobId == jobId)
            {
                _cancelWarning = "";
                UpdateReadiness();
            }
            OperationStatus = "Cancellation requested; it may take time. Ollama does not confirm when inference stops.";
        }
        catch (Exception ex)
        {
            OperationStatus = SafeMessage(ex);
            if (_answerBusy && _answerJobId == jobId)
            {
                _cancelWarning = $"Cancellation request failed: {SafeMessage(ex)}";
                UpdateReadiness();
            }
            if (isIndex && _activeJobId == jobId && _indexOperation?.Active == true)
            {
                _indexOperation = _indexOperation with
                {
                    CancelRequested = false,
                    Error = $"Cancellation request failed: {SafeMessage(ex)}",
                };
                OperationStatus = $"Cancellation request failed: {SafeMessage(ex)}";
                UpdateReadiness();
            }
        }
    }

    internal async Task RefreshRepositoryAndModelAsync()
    {
        await _refreshGate.WaitAsync(_shutdown.Token);
        try
        {
            var repositories = PresentationContract.Repositories(await _api.RepositoriesAsync(_shutdown.Token));
            var models = PresentationContract.Models(await _api.ModelsAsync(_shutdown.Token));
            var active = await _api.IndexBuildActiveAsync(_shutdown.Token);
            await _dispatch(() =>
            {
                var previousRepository = SelectedRepository;
                var repositoryId = previousRepository?.Id;
                var modelName = SelectedModel?.Name;
                foreach (var repository in repositories)
                    if (repository.Ready) _autoIndexAttempted.Remove(repository.Id);
                Repositories.Clear();
                if (repositories.Count > 1)
                {
                    Repositories.Add(RepositoryItem.All(repositories));
                }
                foreach (var repo in repositories) Repositories.Add(repo);
                if (previousRepository?.Id == "all" && !Repositories.Any(r => r.Id == "all"))
                    _repositorySelectionLost = true;
                else if (previousRepository is not null && !Repositories.Any(r => r.Id == previousRepository.Id))
                    Repositories.Add(previousRepository with
                    {
                        Availability = "Previously selected repository is unavailable. Select another repository.",
                        Available = false,
                        Ready = false,
                        State = "unavailable",
                    });
                OnPropertyChanged(nameof(CanSelectRepository));
                Models.Clear();
                foreach (var model in models) Models.Add(model);
                _indexBuildActive = active;
                _indexStatusObserved = true;
                _connected = true;
                ConnectionStatus = "Local / connected";
                SelectedRepository = repositoryId is null && !_repositorySelectionLost
                    ? Repositories.FirstOrDefault(r => r.Id != "all")
                    : Repositories.FirstOrDefault(r => r.Id == repositoryId);
                SelectedModel = Models.FirstOrDefault(m => m.Name == modelName) ??
                    Models.FirstOrDefault(m => m.Installed) ?? Models.FirstOrDefault();
                UpdateReadiness();
            });
        }
        finally
        {
            _refreshGate.Release();
        }
    }

    private async Task PollFreshnessAsync()
    {
        while (!_shutdown.IsCancellationRequested)
        {
            try
            {
                await Task.Delay(TimeSpan.FromSeconds(5), _shutdown.Token);
                if (_busy) continue;
                await RefreshRepositoryAndModelAsync();
            }
            catch (OperationCanceledException) { break; }
            catch (Exception ex)
            {
                await _dispatch(() =>
                {
                    _connected = false;
                    ConnectionStatus = $"Local / {SafeMessage(ex)}";
                    UpdateReadiness();
                });
            }
        }
    }

    internal async Task BuildIndexAsync()
    {
        if (!CanBuildIndex || SelectedRepository is null) return;
        var repository = SelectedRepository;
        _busy = true;
        _indexOperation = new IndexOperation(repository.Id, repository.Label, "submitting", "", null, null, false);
        UpdateReadiness();
        RaiseCommands();
        AskAvailability = "Index build in progress";
        try
        {
            var job = await _api.SubmitIndexBuildAsync(
                repository.Id,
                cancellationToken: _shutdown.Token);
            _activeJobId = job.Id;
            _indexOperation = _indexOperation with { HasJob = true, State = "running" };
            UpdateReadiness();
            await PollJobAsync(job.Id, "Index");
            _activeJobId = null;
            try
            {
                await RefreshRepositoryAndModelAsync();
            }
            catch (Exception ex)
            {
                _connected = false;
                ConnectionStatus = $"Local / {SafeMessage(ex)}";
            }
        }
        catch (Exception ex)
        {
            if (_activeJobId is not null ||
                ex is RagApiException { Code: "transport_error" or "uncertain_submission" or "job_outcome_unknown" })
            {
                _submissionUncertain = true;
                _uncertainOperation = "index";
            }
            OperationStatus = _submissionUncertain
                ? "Index submission outcome unknown. Do not retry until reconciled."
                : $"Index failed: {SafeMessage(ex)}";
            _indexOperation = _indexOperation with
            {
                State = _submissionUncertain ? "unknown" : "failure",
                HasJob = false,
                Error = SafeMessage(ex),
            };
        }
        finally { _activeJobId = null; _busy = false; RaiseCommands(); UpdateReadiness(); }
    }

    internal async Task LoadModelAsync()
    {
        if (!CanLoadModel || SelectedModel is null) return;
        _busy = true;
        RaiseCommands();
        try
        {
            var job = await _api.SubmitModelLoadAsync(
                SelectedModel.Name,
                cancellationToken: _shutdown.Token);
            _activeJobId = job.Id;
            RaiseCommands();
            await PollJobAsync(job.Id, "Model");
            try
            {
                await RefreshRepositoryAndModelAsync();
            }
            catch (Exception ex)
            {
                _connected = false;
                ConnectionStatus = $"Local / {SafeMessage(ex)}";
            }
        }
        catch (Exception ex)
        {
            if (_activeJobId is not null ||
                ex is RagApiException { Code: "transport_error" or "uncertain_submission" or "job_outcome_unknown" })
            {
                _submissionUncertain = true;
                _uncertainOperation = "model";
            }
            OperationStatus = _submissionUncertain
                ? "Model submission outcome unknown. Do not retry until reconciled."
                : $"Model load failed: {SafeMessage(ex)}";
        }
        finally { _activeJobId = null; _busy = false; RaiseCommands(); UpdateReadiness(); }
    }

    internal async Task AskAsync()
    {
        if (_answerBusy)
        {
            _stopRequested = true;
            if (_answerJobId is not null)
            {
                try
                {
                    await _api.CancelJobAsync(_answerJobId, _shutdown.Token);
                    _cancelWarning = "Cancellation requested; waiting for the job to stop.";
                    UpdateReadiness();
                }
                catch (Exception ex)
                {
                    _cancelWarning = $"Cancellation request failed: {SafeMessage(ex)}";
                    UpdateReadiness();
                }
            }
            else
            {
                OperationStatus = "Stop requested; waiting for the submission response.";
            }
            return;
        }
        if (!CanAsk || SelectedRepository is null || SelectedModel is null) return;
        _busy = true;
        _answerBusy = true;
        AnswerProgress = "Answering question · Preparing";
        AgentActivity = "";
        AgentActivityNotice = "";
        OnPropertyChanged(nameof(ShowAnswerProgress));
        _stopRequested = false;
        _cancelWarning = "";
        _attemptWarning = HasAnswer ? "The displayed answer is from the previous request." : "";
        AnswerWarning = _attemptWarning;
        AskButtonText = "Stop";
        UpdateReadiness();
        RaiseCommands();
        var requestQuestion = Question;
        _capturedQuestion = requestQuestion;
        _capturedModel = SelectedModel.Name;
        _capturedMethod = SearchMethod;
        _capturedScope = SelectedRepository.Label;
        _pendingScopeId = SelectedRepository.Id;
        _pendingGeneration = SelectedRepository.Generation;
        _pendingSnapshot = RepositorySnapshot();
        try
        {
            var job = await _api.SubmitAnswerAsync(
                requestQuestion,
                SelectedRepository.Id,
                SelectedModel.Name,
                SearchMethod,
                cancellationToken: _shutdown.Token
            );
            _answerJobId = job.Id;
            _activeJobId = job.Id;
            if (_stopRequested) await CancelOperationAsync();
            await PollJobAsync(job.Id, "Answer");
        }
        catch (Exception ex)
        {
            if (_answerJobId is not null ||
                ex is RagApiException { Code: "transport_error" or "uncertain_submission" or "job_outcome_unknown" })
            {
                _submissionUncertain = true;
                _uncertainOperation = "answer";
            }
            await _dispatch(() =>
            {
                _attemptWarning = _submissionUncertain
                    ? "The new submission outcome is unknown. Do not retry until reconciled."
                    : $"New answer failed: {SafeMessage(ex)}";
                AnswerWarning = _attemptWarning;
            });
        }
        finally
        {
            await _dispatch(() =>
            {
                _busy = false;
                _answerBusy = false;
                OnPropertyChanged(nameof(ShowAnswerProgress));
                _answerJobId = null;
                _activeJobId = null;
                AskButtonText = "Ask";
                RaiseCommands();
                UpdateReadiness();
            });
        }
    }

    private async Task PollJobAsync(string jobId, string kind)
    {
        var job = await JobPoller.RunAsync(
            token => _api.GetJobAsync(jobId, token),
            update =>
            {
                if (kind == "Index" && _indexOperation is not null)
                {
                    _indexOperation = _indexOperation with
                    {
                        State = update.State,
                        Phase = Phase(update),
                        Completed = ProgressCount(update, "completed"),
                        Total = ProgressCount(update, "total"),
                        HasJob = update.State is "queued" or "running" or "cancelling",
                        Error = update.Error is not null && update.Error.TryGetValue("message", out var error)
                            ? error?.ToString() : _indexOperation.Error,
                    };
                    UpdateReadiness();
                }
                if (kind == "Model") ModelStatus = $"{update.State}: {Phase(update)}";
                if (kind == "Answer" && update.State is "queued" or "running" or "cancelling")
                {
                    AnswerProgress = AnswerFormatting.Progress(update, _capturedMethod);
                    if (_capturedMethod == "Agent")
                    {
                        var progress = JsonSerializer.SerializeToElement(update.Progress);
                        AgentActivity = AnswerFormatting.AgentActivity(progress);
                    }
                }
                OperationStatus = $"{kind}: {update.State} — {Phase(update)}";
            },
            _pollDelay,
            3600,
            _shutdown.Token);
        if (job.State == "failure")
            OperationStatus = $"{kind} failed: " +
                (job.Error is not null && job.Error.TryGetValue("message", out var message)
                    ? message?.ToString() : "The operation failed.");
        if (job.State == "cancelled")
            OperationStatus = $"{kind} cancelled. Ollama does not confirm when inference stops.";
        if (kind == "Answer")
        {
            await RenderAnswerAsync(job);
        }
    }

    private async Task RenderAnswerAsync(JobResponse job)
    {
        if (_capturedMethod == "Agent")
        {
            var activitySource = job.State == "success" && job.Result is not null
                ? JsonSerializer.SerializeToElement(job.Result)
                : JsonSerializer.SerializeToElement(job.Progress);
            AgentActivity = AnswerFormatting.AgentActivity(activitySource);
            AgentActivityNotice = job.State == "failure"
                ? "Agent trace incomplete; no successful answer was returned."
                : "";
        }
        if (job.State != "success" || job.Result is null)
        {
            if (job.State == "cancelled") _cancelWarning = "";
            _attemptWarning = job.State == "cancelled" ? "New answer cancelled." : job.Error is not null &&
                job.Error.TryGetValue("message", out var message)
                ? $"New answer failed: {message}"
                : "New answer failed.";
            AnswerWarning = _attemptWarning;
            return;
        }
        await _dispatch(() =>
        {
            var result = JsonSerializer.SerializeToElement(job.Result);
            var answer = PresentationContract.Answer(result, new MermaidPreviewRenderer(_api));
            if (_cancelWarning.StartsWith("Cancellation requested", StringComparison.Ordinal))
                _cancelWarning = "The answer completed after cancellation was requested.";
            CapturedContext = answer.Context;
            AnswerDetails = answer.Details;
            AnswerTimings = AnswerFormatting.Timings(result);
            AnswerText = answer.Text;
            HasAnswer = !string.IsNullOrEmpty(AnswerText);
            AnswerWarning = answer.Warning;
            _resultWarning = answer.Warning;
            _attemptWarning = "";
            _answerScopeId = _pendingScopeId;
            _answerGeneration = _pendingGeneration;
            _answerSnapshot = _pendingSnapshot;
            CancelMermaidPreviews();
            Sources.Clear();
            foreach (var source in answer.Sources) Sources.Add(source);
            _previewCancellation = CancellationTokenSource.CreateLinkedTokenSource(_shutdown.Token);
            _ = RenderMermaidPreviewsAsync(answer.Sources, _previewCancellation.Token);
            UpdateReadiness();
        });
    }

    private async Task RenderMermaidPreviewsAsync(
        IReadOnlyList<SourceItem> sources, CancellationToken cancellationToken)
    {
        var previews = sources.SelectMany(source => source.MermaidDiagrams);
        await Task.WhenAll(previews.Select(preview =>
            preview.RenderAsync(_dispatch, cancellationToken)));
    }

    private void CancelMermaidPreviews()
    {
        if (_previewCancellation is { } cancellation)
        {
            _previewCancellation = null;
            cancellation.Cancel();
            cancellation.Dispose();
        }

        foreach (var diagram in Sources.SelectMany(source => source.MermaidDiagrams))
            diagram.Dispose();
    }

    private static string Phase(JobResponse job) =>
        job.Progress is not null && job.Progress.TryGetValue("phase", out var phase)
            ? phase?.ToString() ?? job.State
            : job.State;

    private static long? ProgressCount(JobResponse job, string key)
    {
        if (job.Progress is null || !job.Progress.TryGetValue(key, out var value)) return null;
        return value switch
        {
            JsonElement { ValueKind: JsonValueKind.Number } number when number.TryGetInt64(out var n) => n,
            int n => n,
            long n => n,
            _ => null,
        };
    }

    private void UpdateReadiness()
    {
        IndexStatus = SelectedRepository?.Availability ??
            (!_connected ? "Repository status unknown; API unavailable." :
             Repositories.Count == 0 ? "No repositories available. Check the API repository configuration." :
             _repositorySelectionLost ? "The previously selected All repositories scope is no longer available. Select a repository." :
             "No repository configured.");
        ModelStatus = SelectedModel is null
            ? (!_connected ? "Model status unknown; API unavailable." : "No model configured.") :
            $"Last observed allocation: {SelectedModel.Allocation}";
        if (_answerBusy)
            AskAvailability = "Answer in progress. Stop requests cancellation; it may take time. Ollama does not confirm when inference stops." +
                (_connected ? "" : " The API is unavailable, so cancellation may fail.");
        else if (!_connected)
            AskAvailability = "API unavailable.";
        else if (_submissionUncertain)
            AskAvailability = "Operation outcome unknown. Reconnect cannot resolve it. Check whether it is still running and inspect its effects before restarting the desktop.";
        else if (_indexBuildActive || _indexOperation?.Active == true)
            AskAvailability = "An index build is active. Ask will be available when it finishes.";
        else if (Repositories.Count == 0)
            AskAvailability = "No repositories available. Check the API repository configuration.";
        else if (SelectedRepository is null)
            AskAvailability = "Select an available repository";
        else if (!SelectedRepository.Ready)
            AskAvailability = "Select an available repository with a current index.";
        else if (SelectedModel?.Installed != true)
            AskAvailability = "Select an installed model";
        else
            AskAvailability = "Ready";
        var stale = HasAnswer && (_answerScopeId != SelectedRepository?.Id ||
            SelectedRepository?.Ready != true ||
            (_answerScopeId != "all" && _answerGeneration != SelectedRepository?.Generation) ||
            (_answerScopeId == "all" && _answerSnapshot != RepositorySnapshot()));
        AnswerWarning = string.Join("\n", new[] {
            _resultWarning, _attemptWarning, _cancelWarning,
            stale ? "This answer is from an earlier scope or index." : ""
        }.Where(s => !string.IsNullOrWhiteSpace(s)));
        IndexPanel = IndexPresentation.Create(SelectedRepository, _indexOperation, _indexBuildActive,
            _submissionUncertain && _uncertainOperation == "index",
            _submissionUncertain && _uncertainOperation != "index", _answerBusy, _indexStatusObserved);
        OnPropertyChanged(nameof(ShowQuestionForm));
        OnPropertyChanged(nameof(ShowOtherUncertainty));
        OnPropertyChanged(nameof(OtherUncertaintyStatus));
        if (_connected && !_busy && !_indexBuildActive && !_submissionUncertain &&
            SelectedRepository is { Available: true, State: "missing" } repo &&
            repo.Id != "all" &&
            _autoIndexAttempted.Add(repo.Id))
            _post(() =>
            {
                if (SelectedRepository?.Id == repo.Id && SelectedRepository.State == "missing" && CanBuildIndex)
                    _ = BuildIndexAsync();
                else
                    _autoIndexAttempted.Remove(repo.Id);
            });
        RaiseCommands();
    }

    private string RepositorySnapshot() =>
        string.Join("\n", Repositories.Where(r => r.Id != "all")
            .OrderBy(r => r.Id, StringComparer.Ordinal)
            .Select(r => $"{r.Id}\0{r.Generation}\0{r.Ready}"));

    private void RaiseCommands()
    {
        if (BuildIndexCommand is RelayCommand b) b.RaiseCanExecuteChanged();
        if (LoadModelCommand is RelayCommand l) l.RaiseCanExecuteChanged();
        if (AskCommand is RelayCommand a) a.RaiseCanExecuteChanged();
        OnPropertyChanged(nameof(CanAsk));
        OnPropertyChanged(nameof(CanBuildIndex));
        OnPropertyChanged(nameof(CanLoadModel));
        OnPropertyChanged(nameof(CanEditQuestion));
        OnPropertyChanged(nameof(CanCancelModel));
        OnPropertyChanged(nameof(ShowStopIcon));
        OnPropertyChanged(nameof(ShowSendIcon));
    }

    private static string SafeMessage(Exception ex) =>
        ex is RagApiException rag ? rag.Message : "The local API request failed.";

    public void Dispose()
    {
        CancelMermaidPreviews();
        _shutdown.Cancel();
        _shutdown.Dispose();
        _api?.Dispose();
    }
}
