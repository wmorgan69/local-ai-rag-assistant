using AvaloniaApp.Api;
using AvaloniaApp.ViewModels;

namespace AvaloniaApp.Tests;

public sealed class JobPollerTests
{
    [Fact]
    public async Task PollsUntilTerminalAndReportsEveryProgressUpdate()
    {
        var responses = new Queue<JobResponse>([
            new("j", "answer", "running", null, null, null, null),
            new("j", "answer", "success", null, null, null, null)]);
        var seen = new List<string>();
        var job = await JobPoller.RunAsync(
            _ => Task.FromResult(responses.Dequeue()),
            progress => seen.Add(progress.State),
            _ => Task.CompletedTask, 3, CancellationToken.None);
        Assert.Equal("success", job.State);
        Assert.Equal(["running", "success"], seen);
    }

    [Fact]
    public async Task ReportsUnknownOutcomeOnPollExhaustion()
    {
        var error = await Assert.ThrowsAsync<RagApiException>(() => JobPoller.RunAsync(
            _ => Task.FromResult(new JobResponse("j", "index", "running", null, null, null, null)),
            _ => { }, _ => Task.CompletedTask, 2, CancellationToken.None));
        Assert.Contains("unknown", error.Message);
        Assert.Equal("job_outcome_unknown", error.Code);
    }

    [Fact]
    public async Task RetriesTransientReadWithoutLosingJob()
    {
        var calls = 0;
        var job = await JobPoller.RunAsync(
            _ =>
            {
                calls++;
                if (calls == 1) throw new RagApiException("Temporary transport error", "transport_error");
                return Task.FromResult(new JobResponse("j", "answer", "success", null, null, null, null));
            },
            _ => { }, _ => Task.CompletedTask, 3, CancellationToken.None);
        Assert.Equal(2, calls);
        Assert.Equal("success", job.State);
    }

    [Fact]
    public async Task DoesNotRetryExpiredResult()
    {
        var calls = 0;
        await Assert.ThrowsAsync<RagApiException>(() => JobPoller.RunAsync(
            _ => { calls++; throw new RagApiException("Expired", "result_expired", 410); },
            _ => { }, _ => Task.CompletedTask, 3, CancellationToken.None));
        Assert.Equal(1, calls);
    }
}
