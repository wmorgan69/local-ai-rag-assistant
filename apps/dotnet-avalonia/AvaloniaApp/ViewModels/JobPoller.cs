using AvaloniaApp.Api;

namespace AvaloniaApp.ViewModels;

public static class JobPoller
{
    public static async Task<JobResponse> RunAsync(
        Func<CancellationToken, Task<JobResponse>> read,
        Action<JobResponse> progress,
        Func<CancellationToken, Task> delay,
        int maxPolls,
        CancellationToken cancellationToken)
    {
        for (var i = 0; i < maxPolls; i++)
        {
            cancellationToken.ThrowIfCancellationRequested();
            JobResponse job;
            try
            {
                job = await read(cancellationToken);
            }
            catch (RagApiException ex) when (ex.Code == "transport_error" || ex.Status is 429 or 503)
            {
                await delay(cancellationToken);
                continue;
            }
            progress(job);
            if (job.State is "success" or "failure" or "cancelled") return job;
            await delay(cancellationToken);
        }
        throw new RagApiException(
            "The job did not reach a terminal state; its outcome is unknown.",
            "job_outcome_unknown");
    }
}
