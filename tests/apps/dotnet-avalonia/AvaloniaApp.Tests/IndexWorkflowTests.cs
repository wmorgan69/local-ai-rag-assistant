using System.Net;
using System.Text;
using System.Text.Json;
using AvaloniaApp.Api;
using AvaloniaApp.ViewModels;

namespace AvaloniaApp.Tests;

public sealed class IndexWorkflowTests
{
    [Fact]
    public async Task RemovedAggregateScopeDoesNotRetainOldWarningsOrSilentlySelectRepository()
    {
        var fixture = new Fixture();
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "all");
        fixture.RemoveA = true;

        await viewModel.RefreshRepositoryAndModelAsync();

        Assert.DoesNotContain(viewModel.Repositories, x => x.Id == "all");
        Assert.Null(viewModel.SelectedRepository);
        Assert.True(viewModel.CanSelectRepository);
        Assert.Contains("no longer available", viewModel.IndexStatus);
        Assert.False(viewModel.CanAsk);

        await viewModel.RefreshRepositoryAndModelAsync();
        foreach (var deferred in fixture.Posted.ToArray()) deferred();
        Assert.Null(viewModel.SelectedRepository);
        Assert.Contains("no longer available", viewModel.IndexStatus);
        Assert.Empty(fixture.SubmittedPaths);
    }

    [Fact]
    public async Task RemovedAggregateWithNoRepositoriesExplainsEmptyState()
    {
        var fixture = new Fixture();
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "all");
        fixture.RemoveAll = true;

        await viewModel.RefreshRepositoryAndModelAsync();

        Assert.Null(viewModel.SelectedRepository);
        Assert.False(viewModel.CanSelectRepository);
        Assert.Contains("No repositories", viewModel.IndexStatus);
        Assert.Contains("configuration", viewModel.IndexStatus);
        Assert.Contains("configuration", viewModel.AskAvailability);
    }

    [Fact]
    public async Task RetryDuringOwnedBuildKeepsSessionJobAndCancellation()
    {
        var fixture = new Fixture();
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshAsync();
        var session = api.SessionId;
        var build = viewModel.BuildIndexAsync();
        await fixture.FirstPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));

        await viewModel.RefreshAsync();
        await viewModel.CancelOperationAsync();

        Assert.Equal(session, api.SessionId);
        Assert.Equal("/v1/jobs/job-a/cancel", fixture.CancelPath);
        Assert.Single(fixture.SubmittedPaths);
        fixture.ReleasePoll.SetResult();
        await build.WaitAsync(TimeSpan.FromSeconds(5));
    }

    [Fact]
    public async Task GlobalBuildShowsWaitingWithoutOfferingCancellation()
    {
        var fixture = new Fixture { GlobalActive = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);

        await viewModel.RefreshRepositoryAndModelAsync();

        Assert.True(viewModel.IndexPanel.ShowMainStatus);
        Assert.Equal("Waiting to build index", viewModel.IndexPanel.MainTitle);
        Assert.Contains("does not identify", viewModel.IndexPanel.MainMessage);
        Assert.False(viewModel.IndexPanel.ShowCancel);
        Assert.False(viewModel.CanBuildIndex);
        Assert.Empty(fixture.Posted);
        await viewModel.CancelOperationAsync();
        Assert.Null(fixture.CancelPath);

        fixture.GlobalActive = false;
        await viewModel.RefreshRepositoryAndModelAsync();
        Assert.Single(fixture.Posted);
    }

    [Fact]
    public async Task OwnedBuildKeepsItsTargetAndCancelAfterSelectionChanges()
    {
        var fixture = new Fixture();
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();

        var build = viewModel.BuildIndexAsync();
        await fixture.FirstPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");

        Assert.True(viewModel.IndexPanel.ShowCancel);
        Assert.Contains("Repository A", viewModel.IndexPanel.SidebarMessage);
        Assert.Contains("Repository B", viewModel.IndexPanel.MainMessage);
        Assert.Contains("Embedding", viewModel.IndexPanel.SidebarMessage);
        await viewModel.CancelOperationAsync();
        Assert.Equal("/v1/jobs/job-a/cancel", fixture.CancelPath);
        Assert.False(viewModel.IndexPanel.ShowCancel);
        Assert.Contains("Cancellation requested", viewModel.IndexPanel.SidebarMessage);

        fixture.ReleasePoll.SetResult();
        await build.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.False(viewModel.IndexPanel.ShowCancel);
        Assert.Contains("cancelled", viewModel.IndexPanel.SidebarMessage, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task FailedCancellationRemainsVisibleAndCanBeRetried()
    {
        var fixture = new Fixture { FailCancel = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        var build = viewModel.BuildIndexAsync();
        await fixture.FirstPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));

        await viewModel.CancelOperationAsync();

        Assert.True(viewModel.IndexPanel.ShowCancel);
        Assert.Contains("Cancellation request failed", viewModel.IndexPanel.SidebarMessage);
        fixture.FailCancel = false;
        await viewModel.CancelOperationAsync();
        Assert.False(viewModel.IndexPanel.ShowCancel);
        fixture.ReleasePoll.SetResult();
        await build.WaitAsync(TimeSpan.FromSeconds(5));
    }

    [Fact]
    public async Task SuccessfulBuildRefreshesRepositoryAndRestoresQuestionForm()
    {
        var fixture = new Fixture { CompleteSuccessfully = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        var build = viewModel.BuildIndexAsync();
        await fixture.FirstPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.False(viewModel.ShowQuestionForm);

        fixture.ReleasePoll.SetResult();
        await build.WaitAsync(TimeSpan.FromSeconds(5));

        Assert.True(viewModel.ShowQuestionForm);
        Assert.True(viewModel.SelectedRepository!.Ready);
        Assert.False(viewModel.IndexPanel.ShowCancel);
    }

    [Fact]
    public async Task LostJobShowsUnknownOutcomeAndDoesNotOfferRetryOrCancel()
    {
        var fixture = new Fixture { ExpireJob = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();

        await viewModel.BuildIndexAsync();

        Assert.Equal("Index outcome unknown", viewModel.IndexPanel.MainTitle);
        Assert.Contains("unknown", viewModel.IndexPanel.MainMessage, StringComparison.OrdinalIgnoreCase);
        Assert.False(viewModel.IndexPanel.ShowCancel);
        Assert.False(viewModel.CanBuildIndex);
    }

    [Fact]
    public async Task SuccessfulModelLoadRefreshesReportedAllocation()
    {
        var fixture = new Fixture { CompleteModelLoad = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();

        await viewModel.LoadModelAsync();

        Assert.Equal("100% GPU", viewModel.SelectedModel!.Allocation);
        Assert.Equal("Last observed allocation: 100% GPU", viewModel.ModelStatus);
    }

    [Fact]
    public async Task CancellingJobRemainsAnOwnedIndexUntilTerminal()
    {
        var fixture = new Fixture { ReportCancelling = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        var build = viewModel.BuildIndexAsync();
        await fixture.FirstPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));

        await viewModel.CancelOperationAsync();
        fixture.ReleasePoll.SetResult();
        await fixture.CancellingPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));

        Assert.True(viewModel.IndexPanel.ShowMainStatus);
        Assert.Contains("Cancelling", viewModel.IndexPanel.SidebarMessage);
        Assert.False(viewModel.IndexPanel.ShowCancel);
        Assert.False(viewModel.CanCancelModel);
        fixture.ReleaseFinalPoll.SetResult();
        await build.WaitAsync(TimeSpan.FromSeconds(5));
    }

    [Fact]
    public async Task UncertainModelSubmissionIsNotDescribedAsAnIndexFailure()
    {
        var fixture = new Fixture { FailModelSubmission = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();

        await viewModel.LoadModelAsync();

        Assert.False(viewModel.IndexPanel.ShowMainStatus);
        Assert.False(viewModel.IndexPanel.ShowSidebarStatus);
        Assert.True(viewModel.ShowOtherUncertainty);
        Assert.Contains("operation outcome is unknown", viewModel.OtherUncertaintyStatus);
        Assert.Contains("Reconnect cannot resolve", viewModel.AskAvailability);
        Assert.False(viewModel.CanBuildIndex);
    }

    [Fact]
    public async Task SwitchingToFailedIndexWhileAnswerRunsKeepsStopAvailable()
    {
        var fixture = new Fixture { FailBuild = true, RepositoryBReady = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        await viewModel.BuildIndexAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");
        viewModel.Question = "Synthetic question";

        var answer = viewModel.AskAsync();
        await fixture.AnswerPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "a");

        Assert.True(viewModel.ShowQuestionForm);
        Assert.True(viewModel.CanAsk);
        Assert.Equal("Stop", viewModel.AskButtonText);
        Assert.Contains("Answer in progress", viewModel.AskAvailability);
        await viewModel.AskAsync();
        Assert.Equal("/v1/jobs/answer-id/cancel", fixture.CancelPath);
        fixture.ReleaseAnswerPoll.SetResult();
        await answer.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.False(viewModel.ShowQuestionForm);
    }

    [Fact]
    public async Task AnswerProgressIncludesPhaseElapsedAndIterativeStatus()
    {
        var fixture = new Fixture { RepositoryBReady = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");
        viewModel.Question = "Synthetic question";
        viewModel.SearchMethod = "Iterative";
        var answer = viewModel.AskAsync();
        await fixture.AnswerPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));
        var progress = typeof(MainViewModel).GetProperty("AnswerProgress")?.GetValue(viewModel) as string;
        fixture.ReleaseAnswerPoll.SetResult();
        await answer.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.NotNull(progress);
        Assert.Contains("Model response", progress);
        Assert.Contains("2.7s", progress);
        Assert.Contains("Model calls: 1", progress);
        Assert.Contains("Literal searches: 1", progress);
    }

    [Fact]
    public async Task AgentSelectionSendsCanonicalMethodAndRetainsFailureTrace()
    {
        var fixture = new Fixture { RepositoryBReady = true, AnswerFails = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");
        viewModel.Question = "Synthetic question";
        viewModel.SearchMethodSelection = "Agent (experimental)";

        Assert.Equal("Agent", viewModel.SearchMethod);
        var answer = viewModel.AskAsync();
        await fixture.AnswerPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));

        Assert.Contains("Model decisions: 2 of 5", viewModel.AnswerProgress);
        Assert.Contains("Tool steps: 1 of 4", viewModel.AnswerProgress);
        Assert.Contains("1. Search — complete", viewModel.AgentActivity);

        fixture.ReleaseAnswerPoll.SetResult();
        await answer.WaitAsync(TimeSpan.FromSeconds(5));

        using var submitted = JsonDocument.Parse(fixture.SubmittedAnswerBody!);
        Assert.Equal("Agent", submitted.RootElement.GetProperty("method").GetString());
        Assert.Contains("Stop reason: tool_step_limit", viewModel.AgentActivity);
        Assert.Contains("\"query\": \"find widget\"", viewModel.AgentActivity);
        Assert.Equal("Agent trace incomplete; no successful answer was returned.",
            viewModel.AgentActivityNotice);
    }

    [Fact]
    public async Task SuccessfulAgentAnswerRetainsFinalTraceAndRenderedSources()
    {
        var fixture = new Fixture { RepositoryBReady = true, CompleteAgentSuccessfully = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");
        viewModel.Question = "Synthetic question";
        viewModel.SearchMethodSelection = "Agent (experimental)";

        var answer = viewModel.AskAsync();
        await fixture.AnswerPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));
        fixture.ReleaseAnswerPoll.SetResult();
        await answer.WaitAsync(TimeSpan.FromSeconds(5));

        Assert.True(viewModel.HasAnswer);
        Assert.Equal("Agent answer [1]", viewModel.AnswerText);
        Assert.Single(viewModel.Sources);
        Assert.Contains("Stop reason: answered", viewModel.AgentActivity);
        Assert.Contains("Model decisions: 3 of 5", viewModel.AgentActivity);
        Assert.Contains("Tool steps: 2 of 4", viewModel.AgentActivity);
        Assert.Contains("1. Inspect — complete", viewModel.AgentActivity);
        Assert.DoesNotContain("unreturned inspected text", viewModel.AgentActivity);
        Assert.Empty(viewModel.AgentActivityNotice);
    }

    [Fact]
    public async Task FailedAnswerCancellationRemainsVisibleAfterReadinessRefresh()
    {
        var fixture = new Fixture { RepositoryBReady = true, FailCancel = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");
        viewModel.Question = "Synthetic question";
        var answer = viewModel.AskAsync();
        await fixture.AnswerPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));
        await viewModel.AskAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");
        var warning = viewModel.AnswerWarning;
        fixture.ReleaseAnswerPoll.SetResult();
        await answer.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.Contains("cancel", warning, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("failed", warning, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task FailedAnswerCancellationRemainsVisibleWhenAnswerFails()
    {
        var fixture = new Fixture { RepositoryBReady = true, FailCancel = true, AnswerFails = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");
        viewModel.Question = "Synthetic question";
        var answer = viewModel.AskAsync();
        await fixture.AnswerPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));
        await viewModel.AskAsync();
        fixture.ReleaseAnswerPoll.SetResult();
        await answer.WaitAsync(TimeSpan.FromSeconds(5));
        Assert.Contains("Cancellation request failed", viewModel.AnswerWarning);
        Assert.Contains("New answer failed", viewModel.AnswerWarning);
    }

    [Fact]
    public async Task MalformedCompletenessMetadataDoesNotMakeCompletedAnswerUncertain()
    {
        var fixture = new Fixture { RepositoryBReady = true, AnswerHasMalformedCompleteness = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");
        viewModel.Question = "Synthetic question";

        var answer = viewModel.AskAsync();
        await fixture.AnswerPoll.Task.WaitAsync(TimeSpan.FromSeconds(5));
        fixture.ReleaseAnswerPoll.SetResult();
        await answer.WaitAsync(TimeSpan.FromSeconds(5));

        Assert.True(viewModel.HasAnswer);
        Assert.Contains("completeness information", viewModel.AnswerWarning);
        Assert.False(viewModel.ShowOtherUncertainty);
        Assert.True(viewModel.CanAsk);
        Assert.Single(viewModel.Sources);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task UnknownIndexPreservesLastGlobalObservationAfterDisconnect(bool active)
    {
        var fixture = new Fixture { ExpireJob = true };
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        await viewModel.BuildIndexAsync();
        fixture.GlobalActive = active;
        await viewModel.RefreshRepositoryAndModelAsync();
        fixture.FailModels = true;

        await viewModel.RefreshAsync();

        Assert.Contains(active ? "last reported an active" : "reported no active",
            viewModel.IndexPanel.SidebarMessage, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("outcome unknown", viewModel.IndexPanel.SidebarMessage, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public async Task DeferredAutomaticBuildDoesNotBuildANewlySelectedRepository()
    {
        var fixture = new Fixture();
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        var deferred = Assert.Single(fixture.Posted);
        viewModel.SelectedRepository = viewModel.Repositories.Single(x => x.Id == "b");

        deferred();

        Assert.Empty(fixture.SubmittedPaths);
    }

    [Fact]
    public async Task MissingSelectionDoesNotTriggerBuildForAnotherRepository()
    {
        var fixture = new Fixture();
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);
        await viewModel.RefreshRepositoryAndModelAsync();
        var deferred = Assert.Single(fixture.Posted);
        fixture.RemoveA = true;

        await viewModel.RefreshRepositoryAndModelAsync();
        deferred();

        Assert.Equal("a", viewModel.SelectedRepository!.Id);
        Assert.False(viewModel.SelectedRepository.Available);
        Assert.False(viewModel.CanBuildIndex);
        Assert.Empty(fixture.SubmittedPaths);
        Assert.Single(fixture.Posted);
    }

    [Fact]
    public async Task AutomaticIndexCanRetryAfterRepositoryBecomesMissingAgain()
    {
        var fixture = new Fixture();
        using var api = fixture.Client();
        using var viewModel = fixture.ViewModel(api);

        await viewModel.RefreshRepositoryAndModelAsync();
        Assert.Single(fixture.Posted);

        fixture.RepositoryAReady = true;
        await viewModel.RefreshRepositoryAndModelAsync();
        fixture.RepositoryAReady = false;
        await viewModel.RefreshRepositoryAndModelAsync();

        Assert.Equal(2, fixture.Posted.Count);
    }

    private sealed class Fixture
    {
        public bool GlobalActive { get; set; }
        public bool FailCancel { get; set; }
        public bool CompleteSuccessfully { get; set; }
        public bool CompleteModelLoad { get; set; }
        public bool ExpireJob { get; set; }
        public bool RemoveA { get; set; }
        public bool RemoveAll { get; set; }
        public bool ReportCancelling { get; set; }
        public bool FailModelSubmission { get; set; }
        public bool FailBuild { get; set; }
        public bool RepositoryBReady { get; set; }
        public bool AnswerHasMalformedCompleteness { get; set; }
        public bool AnswerFails { get; set; }
        public bool CompleteAgentSuccessfully { get; set; }
        public bool FailModels { get; set; }
        public bool RepositoryAReady { get; set; }
        private bool _modelLoaded;
        private bool _answerActive;
        public List<Action> Posted { get; } = [];
        public List<string> SubmittedPaths { get; } = [];
        public string? SubmittedAnswerBody { get; private set; }
        private string? SubmittedAnswerMethod { get; set; }
        public string? CancelPath { get; private set; }
        public TaskCompletionSource FirstPoll { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource ReleasePoll { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource CancellingPoll { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource ReleaseFinalPoll { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource AnswerPoll { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        public TaskCompletionSource ReleaseAnswerPoll { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);
        private int _polls;

        public RagApiClient Client() => new("http://fixture.invalid", "synthetic-token",
            new HttpClient(new Handler(RespondAsync)));

        public MainViewModel ViewModel(RagApiClient api) => new(
            api, action => { action(); return Task.CompletedTask; },
            action => Posted.Add(action), _ =>
            {
                if (_answerActive)
                {
                    AnswerPoll.TrySetResult();
                    return ReleaseAnswerPoll.Task;
                }
                if (_polls == 1)
                {
                    FirstPoll.TrySetResult();
                    return ReleasePoll.Task;
                }
                CancellingPoll.TrySetResult();
                return ReleaseFinalPoll.Task;
            });

        private Task<HttpResponseMessage> RespondAsync(HttpRequestMessage request, CancellationToken _)
        {
            var path = request.RequestUri!.AbsolutePath;
            if (path == "/v1/sessions")
                return Reply(HttpStatusCode.Created,
                    """{"session_id":"fixture","session_credential":"fixture","expires_in_seconds":1800}""");
            if (path == "/v1/repositories")
                return Reply(HttpStatusCode.OK, RemoveAll ? """{"repositories":[]}""" : RepositoryBReady ? """
                    {"repositories":[
                    {"id":"a","label":"Repository A","available":true,"index":{"state":"missing","current":false}},
                    {"id":"b","label":"Repository B","available":true,"index":{"state":"ready","current":true,"generation":"g"}}]}
                    """ : RemoveA ? """
                    {"repositories":[
                    {"id":"b","label":"Repository B","available":true,"index":{"state":"missing","current":false}}]}
                    """ : RepositoryAReady ? """
                    {"repositories":[
                    {"id":"a","label":"Repository A","available":true,"index":{"state":"ready","current":true,"generation":"g"}},
                    {"id":"b","label":"Repository B","available":true,"index":{"state":"missing","current":false}}]}
                    """ : """
                    {"repositories":[
                    {"id":"a","label":"Repository A","available":true,"index":{"state":"missing","current":false}},
                    {"id":"b","label":"Repository B","available":true,"index":{"state":"missing","current":false}}]}
                    """);
            if (path == "/v1/models")
            {
                if (FailModels)
                    return Reply(HttpStatusCode.ServiceUnavailable,
                        """{"error":{"code":"unavailable","message":"Unavailable"}}""");
                return Reply(HttpStatusCode.OK, _modelLoaded
                    ? """{"configured":["model"],"installed":["model"],"allocations":{"model":{"allocation":"100% GPU"}}}"""
                    : """{"configured":["model"],"installed":["model"],"allocations":{}}""");
            }
            if (path == "/v1/index-build-status")
                return Reply(HttpStatusCode.OK, GlobalActive
                    ? """{"index_build_active":true}""" : """{"index_build_active":false}""");
            if (path == "/v1/model-load-jobs")
                return FailModelSubmission
                    ? Reply(HttpStatusCode.InternalServerError,
                        """{"error":{"code":"server_error","message":"Unknown outcome."}}""")
                    : Reply(HttpStatusCode.Accepted,
                        """{"id":"model-job","operation":"model-load","state":"running"}""");
            if (path == "/v1/jobs/model-job" && CompleteModelLoad)
            {
                _modelLoaded = true;
                return Reply(HttpStatusCode.OK,
                    """{"id":"model-job","operation":"model-load","state":"success"}""");
            }
            if (path == "/v1/answer-jobs") return SubmitAnswerAsync(request);
            if (path == "/v1/jobs/answer-id")
                return Reply(HttpStatusCode.OK, ReleaseAnswerPoll.Task.IsCompleted
                    ? AnswerFails ? SubmittedAnswerMethod == "Agent" ? """
                        {"id":"answer-id","operation":"answer","state":"failure",
                         "progress":{"details":{"model_calls":2,"tool_steps":1,"stop_reason":"tool_step_limit",
                          "activity":[{"sequence":1,"action":"Search","status":"complete",
                           "request":{"query":"find widget"},"result":{"sources":["S1"]}}]}},
                         "error":{"message":"Synthetic failure"}}
                        """ : """{"id":"answer-id","operation":"answer","state":"failure","error":{"message":"Synthetic failure"}}"""
                    : CompleteAgentSuccessfully ? """
                        {"id":"answer-id","operation":"answer","state":"success","result":{
                         "answer":"Agent answer [1]",
                         "attribution":{"question":"Synthetic question","model":"model","method":"Agent","repository_scope":"b"},
                         "sources":[{"repository":"b","path":"src/widget.cs","start_line":4,"end_line":8,"excerpt":"selected source"}],
                         "warnings":[],"evidence_numbers":[1],"incomplete_source_numbers":[],
                         "details":{"model_calls":3,"tool_steps":2,"stop_reason":"answered",
                          "activity":[{"sequence":1,"action":"Inspect","status":"complete",
                           "request":{"source_id":"S1"},
                           "result":{"source_id":"S1","path":"src/widget.cs","excerpt":"unreturned inspected text"}},
                           {"sequence":2,"action":"Finish","status":"answered",
                            "request":{"evidence":["S1"]},"result":{"source_ids":["S1"]}}]},
                         "timings":{"Total":1.0}}}
                        """
                    : AnswerHasMalformedCompleteness ? """
                        {"id":"answer-id","operation":"answer","state":"success","result":{
                         "answer":"Answer [1]","attribution":{"question":"q","model":"model","method":"Semantic","repository_scope":"b"},
                         "sources":[{"repository":"b","path":"a.cs","start_line":1,"end_line":2,"excerpt":"source text"}],
                         "warnings":[],"evidence_numbers":[],"incomplete_source_numbers":["1"],"details":{},"timings":{}}}
                        """ : """{"id":"answer-id","operation":"answer","state":"cancelled"}"""
                    : SubmittedAnswerMethod == "Agent" ? """
                        {"id":"answer-id","operation":"answer","state":"running","progress":{
                         "phase":"Model response","elapsed":2.7,
                         "details":{"model_calls":2,"tool_steps":1,
                          "activity":[{"sequence":1,"action":"Search","status":"complete",
                           "request":{"query":"find widget"},"result":{"sources":["S1"]}}]}}}
                        """ : """{"id":"answer-id","operation":"answer","state":"running","progress":{"phase":"Model response","elapsed":2.7,"details":{"model_calls":1,"rounds":[[1,["ui"]]],"stage":"Searching"}}}""");
            if (path.EndsWith("/index-jobs", StringComparison.Ordinal))
            {
                SubmittedPaths.Add(path);
                return Reply(HttpStatusCode.Accepted,
                    """{"id":"job-a","operation":"index-build","state":"running"}""");
            }
            if (path.EndsWith("/cancel", StringComparison.Ordinal))
            {
                CancelPath = path;
                if (FailCancel)
                    return Reply(HttpStatusCode.BadRequest,
                        """{"error":{"code":"cancel_failed","message":"Could not cancel."}}""");
                return Reply(HttpStatusCode.OK,
                    """{"id":"job-a","operation":"index-build","state":"running"}""");
            }
            if (path == "/v1/jobs/job-a")
            {
                if (ExpireJob)
                    return Reply(HttpStatusCode.Gone,
                        """{"error":{"code":"result_expired","message":"Result expired."}}""");
                _polls++;
                if (FailBuild)
                    return Reply(HttpStatusCode.OK, """
                        {"id":"job-a","operation":"index-build","state":"failure",
                         "error":{"message":"Synthetic index failure."}}
                        """);
                if (_polls == 1)
                {
                    return Reply(HttpStatusCode.OK, """
                        {"id":"job-a","operation":"index-build","state":"running",
                         "progress":{"phase":"Embedding","completed":4,"total":10}}
                        """);
                }
                if (_polls == 2 && ReportCancelling)
                    return Reply(HttpStatusCode.OK, """
                        {"id":"job-a","operation":"index-build","state":"cancelling",
                         "progress":{"phase":"Embedding","completed":4,"total":10}}
                        """);
                if (CompleteSuccessfully)
                {
                    RepositoryAReady = true;
                    return Reply(HttpStatusCode.OK,
                        """{"id":"job-a","operation":"index-build","state":"success"}""");
                }
                return Reply(HttpStatusCode.OK,
                    """{"id":"job-a","operation":"index-build","state":"cancelled"}""");
            }
            throw new InvalidOperationException($"Unexpected fixture path {path}");
        }

        private async Task<HttpResponseMessage> SubmitAnswerAsync(HttpRequestMessage request)
        {
            SubmittedAnswerBody = await request.Content!.ReadAsStringAsync();
            using var body = JsonDocument.Parse(SubmittedAnswerBody);
            SubmittedAnswerMethod = body.RootElement.GetProperty("method").GetString();
            _answerActive = true;
            return await Reply(HttpStatusCode.Accepted,
                """{"id":"answer-id","operation":"answer","state":"running"}""");
        }

        private static Task<HttpResponseMessage> Reply(HttpStatusCode status, string body) =>
            Task.FromResult(new HttpResponseMessage(status)
            {
                Content = new StringContent(body, Encoding.UTF8, "application/json"),
            });
    }

    private sealed class Handler(Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> respond)
        : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request, CancellationToken cancellationToken) =>
            respond(request, cancellationToken);
    }
}
