using AvaloniaApp.ViewModels;
using AvaloniaApp.Api;
using System.Net;
using System.Text;

namespace AvaloniaApp.Tests;

[CollectionDefinition("Environment variables", DisableParallelization = true)]
public sealed class EnvironmentVariablesCollection;

[Collection("Environment variables")]
public sealed class RetryInitializationTests
{
    [Fact]
    public async Task RejectedInitialCredentialCanBeReloadedOnRetry()
    {
        var creations = 0;
        var requests = new List<string>();
        (RagApiClient?, string?) Factory()
        {
            creations++;
            return (new RagApiClient("http://fixture.invalid", "synthetic",
                new HttpClient(new FixtureHandler(requests, rejectSession: creations == 1))), null);
        }
        using var viewModel = new MainViewModel(Factory, action =>
        {
            action();
            return Task.CompletedTask;
        }, _ => { }, _ => Task.CompletedTask);

        await viewModel.RefreshAsync();
        Assert.NotEqual("Local / connected", viewModel.ConnectionStatus);
        await viewModel.RefreshAsync();

        Assert.Equal(2, creations);
        Assert.Equal("Local / connected", viewModel.ConnectionStatus);
        Assert.DoesNotContain(requests, p => p.Contains("jobs", StringComparison.Ordinal));
    }

    [Fact]
    public async Task RetryCreatesClientOnlyAfterInitializationFailureAndKeepsItForLaterRetries()
    {
        var creations = 0;
        var requests = new List<string>();
        var handler = new FixtureHandler(requests);
        (RagApiClient?, string?) Factory() => ++creations == 1
            ? (null, "Synthetic configuration failure")
            : (new RagApiClient("http://fixture.invalid", "synthetic", new HttpClient(handler)), null);
        using var viewModel = new MainViewModel(Factory, action =>
        {
            action();
            return Task.CompletedTask;
        }, _ => { }, _ => Task.CompletedTask);
        Assert.Contains("Synthetic configuration failure", viewModel.ConnectionStatus);

        await viewModel.RefreshAsync();
        await viewModel.RefreshAsync();

        Assert.Equal("Local / connected", viewModel.ConnectionStatus);
        Assert.Equal(2, creations);
        Assert.Equal(1, requests.Count(p => p == "/v1/sessions"));
        Assert.DoesNotContain(requests, p => p.Contains("jobs", StringComparison.Ordinal));
    }

    [Fact]
    public async Task RetryReloadsConfigurationAfterClientInitializationFailure()
    {
        var original = Environment.GetEnvironmentVariable("RAG_API_TOKEN_FILE");
        try
        {
            Environment.SetEnvironmentVariable("RAG_API_TOKEN_FILE", null);
            using var viewModel = new MainViewModel();
            Assert.Contains("RAG_API_TOKEN_FILE", viewModel.ConnectionStatus);

            Environment.SetEnvironmentVariable("RAG_API_TOKEN_FILE",
                Path.Combine(Path.GetTempPath(), Guid.NewGuid().ToString("N")));
            await viewModel.RefreshAsync();

            Assert.Contains("credential file is unavailable", viewModel.ConnectionStatus);
            Assert.False(viewModel.CanAsk);
            Assert.Contains("unknown", viewModel.IndexStatus, StringComparison.OrdinalIgnoreCase);
            Assert.Contains("unknown", viewModel.ModelStatus, StringComparison.OrdinalIgnoreCase);
        }
        finally
        {
            Environment.SetEnvironmentVariable("RAG_API_TOKEN_FILE", original);
        }
    }

    private sealed class FixtureHandler(List<string> requests, bool rejectSession = false) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            var path = request.RequestUri!.AbsolutePath;
            requests.Add(path);
            if (path == "/v1/sessions" && rejectSession)
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.Unauthorized)
                {
                    Content = new StringContent(
                        """{"error":{"code":"invalid_token","message":"Credential rejected."}}""",
                        Encoding.UTF8, "application/json"),
                });
            var body = path switch
            {
                "/v1/sessions" => """{"session_id":"fixture","session_credential":"fixture","expires_in_seconds":1800}""",
                "/v1/repositories" => """{"repositories":[]}""",
                "/v1/models" => """{"configured":[],"installed":[],"allocations":{}}""",
                "/v1/index-build-status" => """{"index_build_active":false}""",
                _ => throw new InvalidOperationException(path),
            };
            return Task.FromResult(new HttpResponseMessage(path == "/v1/sessions"
                ? HttpStatusCode.Created : HttpStatusCode.OK)
            {
                Content = new StringContent(body, Encoding.UTF8, "application/json"),
            });
        }
    }
}
