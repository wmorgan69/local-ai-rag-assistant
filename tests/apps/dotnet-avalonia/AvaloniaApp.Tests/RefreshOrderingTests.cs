using System.Net;
using System.Text;
using AvaloniaApp.Api;
using AvaloniaApp.ViewModels;

namespace AvaloniaApp.Tests;

public sealed class RefreshOrderingTests
{
    [Fact]
    public async Task OlderRefreshCannotOverwriteNewerReadiness()
    {
        var firstRead = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var reads = 0;
        using var handler = new Handler(async request =>
        {
            var path = request.RequestUri!.AbsolutePath;
            if (path == "/v1/repositories")
            {
                var number = Interlocked.Increment(ref reads);
                if (number == 1)
                {
                    firstRead.SetResult();
                    await release.Task;
                }
                return Reply(HttpStatusCode.OK, number == 1
                    ? """{"repositories":[{"id":"r","label":"Repo","available":true,"index":{"state":"stale","current":false}}]}"""
                    : """{"repositories":[{"id":"r","label":"Repo","available":true,"index":{"state":"ready","current":true}}]}""");
            }
            return path switch
            {
                "/v1/sessions" => Reply(HttpStatusCode.Created, """{"session_id":"s","session_credential":"c","expires_in_seconds":1800}"""),
                "/v1/models" => Reply(HttpStatusCode.OK, """{"configured":["m"],"installed":["m"],"allocations":{}}"""),
                "/v1/index-build-status" => Reply(HttpStatusCode.OK, """{"index_build_active":false}"""),
                _ => throw new InvalidOperationException(path),
            };
        });
        using var api = new RagApiClient("http://fixture.invalid", "synthetic", new HttpClient(handler));
        using var viewModel = new MainViewModel(api, action =>
        {
            action();
            return Task.CompletedTask;
        }, _ => { }, _ => Task.CompletedTask);
        await api.EnsureSessionAsync();
        var first = viewModel.RefreshRepositoryAndModelAsync();
        await firstRead.Task.WaitAsync(TimeSpan.FromSeconds(5));
        var second = viewModel.RefreshRepositoryAndModelAsync();
        await Task.Delay(100);
        release.SetResult();
        await Task.WhenAll(first, second).WaitAsync(TimeSpan.FromSeconds(5));

        Assert.True(viewModel.SelectedRepository!.Ready);
    }

    private static HttpResponseMessage Reply(HttpStatusCode code, string body) => new(code)
    {
        Content = new StringContent(body, Encoding.UTF8, "application/json"),
    };

    private sealed class Handler(Func<HttpRequestMessage, Task<HttpResponseMessage>> send) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token) =>
            send(request);
    }
}
