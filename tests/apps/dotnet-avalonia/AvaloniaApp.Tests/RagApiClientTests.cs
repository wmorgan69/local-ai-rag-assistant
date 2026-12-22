using System.Net;
using System.Net.Sockets;
using System.Text;
using AvaloniaApp.Api;

namespace AvaloniaApp.Tests;

public sealed class RagApiClientTests
{
    [Fact]
    public async Task CreateSessionUsesClientTokenAndStoresBothSessionHeaders()
    {
        var handler = new StubHandler((request, _) =>
        {
            Assert.Equal(HttpMethod.Post, request.Method);
            Assert.Equal("/v1/sessions", request.RequestUri!.AbsolutePath);
            Assert.Equal("Bearer secret", request.Headers.Authorization!.ToString());
            return new HttpResponseMessage(HttpStatusCode.Created)
            {
                Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));

        await client.CreateSessionAsync();

        Assert.Equal("s1", client.SessionId);
        Assert.Equal("c1", client.SessionCredential);
    }

    [Fact]
    public async Task SessionWithNonPositiveExpiryIsRejectedAndNotStored()
    {
        var handler = new StubHandler((_, _) => new HttpResponseMessage(HttpStatusCode.Created)
        {
            Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":0}"""),
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));

        await Assert.ThrowsAsync<RagApiException>(() => client.CreateSessionAsync());

        Assert.Null(client.SessionId);
        Assert.Null(client.SessionCredential);
    }

    [Fact]
    public async Task JobSubmissionRetainsIdempotencyKeyAndSessionHeaders()
    {
        var submitted = false;
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
                };
            }

            submitted = true;
            Assert.Equal("s1", request.Headers.GetValues("X-Session-ID").Single());
            Assert.Equal("c1", request.Headers.GetValues("X-Session-Credential").Single());
            Assert.Single(request.Headers.GetValues("Idempotency-Key"));
            return new HttpResponseMessage(HttpStatusCode.Accepted)
            {
                Content = Json("""{"id":"j1","operation":"answer","state":"running","progress":{"phase":"retrieving"}}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();

        var first = await client.SubmitAnswerAsync(
            "question",
            "repo-1",
            "model",
            "Semantic");

        Assert.True(submitted);
        Assert.Equal("j1", first.Id);
    }

    [Fact]
    public async Task InvalidSessionCredentialIsReestablishedOnce()
    {
        var sessions = 0;
        var repositories = 0;
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                sessions++;
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json(
                        sessions == 1
                            ? """{"session_id":"old","session_credential":"old","expires_in_seconds":1800}"""
                            : """{"session_id":"new","session_credential":"fresh","expires_in_seconds":1800}"""),
                };
            }
            repositories++;
            if (repositories == 1)
            {
                return new HttpResponseMessage(HttpStatusCode.Forbidden)
                {
                    Content = Json("""{"error":{"code":"invalid_session_credential","message":"expired"}}"""),
                };
            }
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = Json("""{"repositories":[]}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();

        await client.RepositoriesAsync();

        Assert.Equal(2, sessions);
        Assert.Equal("new", client.SessionId);
    }

    [Fact]
    public async Task InvalidSessionReadRetriesWithReplacementSessionExactlyOnce()
    {
        var sessions = 0;
        var repositoryReads = 0;
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                sessions++;
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json(
                        $$"""{"session_id":"s{{sessions}}","session_credential":"c{{sessions}}","expires_in_seconds":1800}"""),
                };
            }

            repositoryReads++;
            Assert.Equal(HttpMethod.Get, request.Method);
            Assert.Equal($"s{repositoryReads}", request.Headers.GetValues("X-Session-ID").Single());
            Assert.Equal($"c{repositoryReads}", request.Headers.GetValues("X-Session-Credential").Single());
            return repositoryReads == 1
                ? new HttpResponseMessage(HttpStatusCode.Forbidden)
                {
                    Content = Json("""{"error":{"code":"invalid_session_credential","message":"expired"}}"""),
                }
                : new HttpResponseMessage(HttpStatusCode.OK)
                {
                    Content = Json("""{"repositories":[]}"""),
                };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();

        await client.RepositoriesAsync();

        Assert.Equal(2, sessions);
        Assert.Equal(2, repositoryReads);
        Assert.Equal("s2", client.SessionId);
    }

    [Fact]
    public async Task FailedSessionReinitializationSurfacesAuthErrorWithoutRetryingRead()
    {
        var sessions = 0;
        var repositoryReads = 0;
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                sessions++;
                return sessions == 1
                    ? new HttpResponseMessage(HttpStatusCode.Created)
                    {
                        Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
                    }
                    : new HttpResponseMessage(HttpStatusCode.Unauthorized)
                    {
                        Content = Json("""{"error":{"code":"invalid_token","message":"credential rejected"}}"""),
                    };
            }

            repositoryReads++;
            return new HttpResponseMessage(HttpStatusCode.Forbidden)
            {
                Content = Json("""{"error":{"code":"invalid_session_credential","message":"expired"}}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();

        var error = await Assert.ThrowsAsync<RagApiException>(() => client.RepositoriesAsync());

        Assert.Equal("invalid_token", error.Code);
        Assert.Equal((int)HttpStatusCode.Unauthorized, error.Status);
        Assert.Equal(2, sessions);
        Assert.Equal(1, repositoryReads);
        Assert.Null(client.SessionId);
    }

    [Fact]
    public async Task UncertainJobSubmissionIsNotReplayedIntoANewSession()
    {
        var sessions = 0;
        var submissions = new List<string>();
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                sessions++;
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json(
                        $$"""{"session_id":"s{{sessions}}","session_credential":"c{{sessions}}","expires_in_seconds":1800}"""),
                };
            }

            submissions.Add(request.Headers.GetValues("Idempotency-Key").Single());
            if (submissions.Count == 1)
            {
                return new HttpResponseMessage(HttpStatusCode.Forbidden)
                {
                    Content = Json("""{"error":{"code":"invalid_session_credential","message":"expired"}}"""),
                };
            }

            return new HttpResponseMessage(HttpStatusCode.Accepted)
            {
                Content = Json("""{"id":"j1","operation":"answer","state":"running"}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();

        await Assert.ThrowsAsync<RagApiException>(() => client.SubmitAnswerAsync(
            "question", "repo-1", "model", "Semantic", "operation-key"));

        Assert.Equal(1, sessions);
        Assert.Single(submissions);
        Assert.Null(client.SessionId);

        var exception = await Assert.ThrowsAsync<RagApiException>(() => client.SubmitAnswerAsync(
            "question", "repo-1", "model", "Semantic", "operation-key"));

        Assert.Equal("idempotency_session_expired", exception.Code);
        Assert.Equal(2, sessions);
        Assert.Single(submissions);
        Assert.Equal("s2", client.SessionId);
    }

    [Fact]
    public async Task CallerCanRetryWithSameKeyWhileTheOriginalSessionIsActive()
    {
        var submissions = new List<string>();
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
                };
            }

            submissions.Add(request.Headers.GetValues("Idempotency-Key").Single());
            if (submissions.Count == 1)
            {
                throw new HttpRequestException("The response was not received.");
            }
            return new HttpResponseMessage(HttpStatusCode.Accepted)
            {
                Content = Json("""{"id":"j1","operation":"answer","state":"running"}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();

        await Assert.ThrowsAsync<RagApiException>(() => client.SubmitAnswerAsync(
            "question", "repo-1", "model", "Semantic", "operation-key"));
        var retry = await client.SubmitAnswerAsync(
            "question", "repo-1", "model", "Semantic", "operation-key");

        Assert.Equal("j1", retry.Id);
        Assert.Equal(new[] { "operation-key", "operation-key" }, submissions);
    }

    [Fact]
    public async Task ExpiredSessionDoesNotRecoverAnExistingJobInANewSession()
    {
        var sessions = 0;
        var jobReads = 0;
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                sessions++;
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json(
                        $$"""{"session_id":"s{{sessions}}","session_credential":"c{{sessions}}","expires_in_seconds":1800}"""),
                };
            }
            if (request.RequestUri.AbsolutePath == "/v1/model-load-jobs")
            {
                return new HttpResponseMessage(HttpStatusCode.Accepted)
                {
                    Content = Json("""{"id":"old-job","operation":"model-load","state":"running"}"""),
                };
            }

            jobReads++;
            return new HttpResponseMessage(HttpStatusCode.Forbidden)
            {
                Content = Json("""{"error":{"code":"invalid_session_credential","message":"expired"}}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();
        await client.SubmitModelLoadAsync("model", "model-load-key");

        await Assert.ThrowsAsync<RagApiException>(() => client.GetJobAsync("old-job"));
        await Assert.ThrowsAsync<RagApiException>(() => client.GetJobAsync("old-job"));

        Assert.Equal(1, sessions);
        Assert.Equal(1, jobReads);
        Assert.Null(client.SessionId);
    }

    [Fact]
    public async Task InFlightSubmissionRemainsOwnedByItsOriginalSession()
    {
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var sessions = 0;
        var jobReads = 0;
        var handler = new BlockingHandler(async (request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                var number = Interlocked.Increment(ref sessions);
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json(
                        $$"""{"session_id":"s{{number}}","session_credential":"c{{number}}","expires_in_seconds":1800}"""),
                };
            }
            if (request.RequestUri.AbsolutePath == "/v1/model-load-jobs")
            {
                Assert.Equal("s1", request.Headers.GetValues("X-Session-ID").Single());
                entered.SetResult();
                await release.Task;
                return new HttpResponseMessage(HttpStatusCode.Accepted)
                {
                    Content = Json("""{"id":"j1","operation":"model-load","state":"running"}"""),
                };
            }
            Interlocked.Increment(ref jobReads);
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = Json("""{"id":"j1","operation":"model-load","state":"running"}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();
        var submission = client.SubmitModelLoadAsync("model");
        await entered.Task;
        await client.CreateSessionAsync();
        release.SetResult();
        await submission;

        var error = await Assert.ThrowsAsync<RagApiException>(() => client.GetJobAsync("j1"));
        Assert.Equal("job_session_expired", error.Code);
        Assert.Equal(0, jobReads);
    }

    [Fact]
    public async Task StaleSessionFailureDoesNotClearANewSession()
    {
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var sessions = 0;
        var handler = new BlockingHandler(async (request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                var number = Interlocked.Increment(ref sessions);
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json(
                        $$"""{"session_id":"s{{number}}","session_credential":"c{{number}}","expires_in_seconds":1800}"""),
                };
            }
            entered.SetResult();
            await release.Task;
            return new HttpResponseMessage(HttpStatusCode.Forbidden)
            {
                Content = Json("""{"error":{"code":"invalid_session_credential","message":"expired"}}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();
        var submission = client.SubmitModelLoadAsync("model");
        await entered.Task;
        await client.CreateSessionAsync();
        release.SetResult();
        await Assert.ThrowsAsync<RagApiException>(() => submission);

        Assert.Equal("s2", client.SessionId);
        Assert.Equal("c2", client.SessionCredential);
    }

    [Fact]
    public async Task StaleGetFailureDoesNotReplaceNewSessionOrRetry()
    {
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var sessions = 0;
        var reads = 0;
        var handler = new BlockingHandler(async (request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                var number = Interlocked.Increment(ref sessions);
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json(
                        $$"""{"session_id":"s{{number}}","session_credential":"c{{number}}","expires_in_seconds":1800}"""),
                };
            }
            if (Interlocked.Increment(ref reads) == 1)
            {
                entered.SetResult();
                await release.Task;
                return new HttpResponseMessage(HttpStatusCode.Forbidden)
                {
                    Content = Json("""{"error":{"code":"invalid_session_credential","message":"expired"}}"""),
                };
            }
            return new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = Json("""{"repositories":[]}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();
        var read = client.RepositoriesAsync();
        await entered.Task;
        await client.CreateSessionAsync();
        release.SetResult();

        await Assert.ThrowsAsync<RagApiException>(() => read);
        Assert.Equal("s2", client.SessionId);
        Assert.Equal(2, sessions);
        Assert.Equal(1, reads);
    }

    [Fact]
    public async Task ConcurrentEnsureSessionCreatesOnlyOneSession()
    {
        var entered = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var sessions = 0;
        var handler = new BlockingHandler(async (_, _) =>
        {
            Interlocked.Increment(ref sessions);
            entered.TrySetResult();
            await release.Task;
            return new HttpResponseMessage(HttpStatusCode.Created)
            {
                Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        var first = client.EnsureSessionAsync();
        await entered.Task;
        var second = client.EnsureSessionAsync();
        release.SetResult();
        await Task.WhenAll(first, second);

        Assert.Equal(1, sessions);
        Assert.Equal("s1", client.SessionId);
    }

    [Fact]
    public async Task OversizedSubmissionIsRejectedBeforeSendingRequest()
    {
        var requests = 0;
        var handler = new StubHandler((request, _) =>
        {
            requests++;
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
                };
            }
            return new HttpResponseMessage(HttpStatusCode.Accepted)
            {
                Content = Json("""{"id":"j1","operation":"answer","state":"running"}"""),
            };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();

        await Assert.ThrowsAsync<RagApiException>(() => client.SubmitAnswerAsync(
            new string('q', 64 * 1024), "repo-1", "model", "Semantic"));

        Assert.Equal(1, requests);
    }

    [Fact]
    public async Task CallerCancellationIsPropagatedWithoutRetryingSubmission()
    {
        var enteredSubmission = new TaskCompletionSource(
            TaskCreationOptions.RunContinuationsAsynchronously);
        var sessions = 0;
        var submissions = 0;
        var handler = new BlockingHandler(async (request, cancellationToken) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
            {
                sessions++;
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
                };
            }

            submissions++;
            enteredSubmission.TrySetResult();
            await Task.Delay(Timeout.Infinite, cancellationToken);
            throw new InvalidOperationException("The canceled request unexpectedly completed.");
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await client.CreateSessionAsync();
        using var cancellation = new CancellationTokenSource();

        var submission = client.SubmitAnswerAsync(
            "question", "repo-1", "model", "Semantic", "operation-key", cancellation.Token);
        await enteredSubmission.Task;
        cancellation.Cancel();

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => submission);
        Assert.Equal(1, sessions);
        Assert.Equal(1, submissions);
    }

    [Fact]
    public async Task InvalidJsonIsRejected()
    {
        var handler = new StubHandler((_, _) => new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = Json("not-json"),
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));

        await Assert.ThrowsAsync<RagApiException>(() => client.RepositoriesAsync());
    }

    [Fact]
    public async Task DuplicateJsonPropertiesAreRejectedAtAnyDepth()
    {
        var handler = new StubHandler((_, _) => new HttpResponseMessage(HttpStatusCode.Created)
        {
            Content = Json("""{"session_id":"one","session_id":"two","session_credential":"c1","expires_in_seconds":1800}"""),
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        await Assert.ThrowsAsync<RagApiException>(() => client.CreateSessionAsync());
    }

    [Fact]
    public async Task MalformedAcceptedSubmissionHasUncertainOutcome()
    {
        var handler = new StubHandler((request, _) =>
            request.RequestUri!.AbsolutePath == "/v1/sessions"
                ? new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json("""{"session_id":"s","session_credential":"c","expires_in_seconds":1800}"""),
                }
                : new HttpResponseMessage(HttpStatusCode.Accepted) { Content = Json("{") });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        var error = await Assert.ThrowsAsync<RagApiException>(() =>
            client.SubmitAnswerAsync("question", "r", "m", "Semantic"));
        Assert.Equal("uncertain_submission", error.Code);
    }

    [Fact]
    public async Task ServerErrorAfterSubmissionIsUncertain()
    {
        var handler = new StubHandler((request, _) =>
            request.RequestUri!.AbsolutePath == "/v1/sessions"
                ? new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json("""{"session_id":"s","session_credential":"c","expires_in_seconds":1800}"""),
                }
                : new HttpResponseMessage(HttpStatusCode.InternalServerError)
                {
                    Content = Json("""{"error":{"code":"internal_error","message":"error"}}"""),
                });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));
        var error = await Assert.ThrowsAsync<RagApiException>(() =>
            client.SubmitAnswerAsync("question", "r", "m", "Semantic"));
        Assert.Equal("uncertain_submission", error.Code);
    }

    [Fact]
    public async Task OversizedResponseIsRejected()
    {
        var handler = new StubHandler((_, _) => new HttpResponseMessage(HttpStatusCode.OK)
        {
            Content = new ByteArrayContent(new byte[1024 * 1024 + 1]),
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));

        await Assert.ThrowsAsync<RagApiException>(() => client.RepositoriesAsync());
    }

    [Fact]
    public async Task MermaidPreviewUsesAuthenticatedSharedApi()
    {
        var png = MermaidPreviewTests.ValidPng();
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
                };
            Assert.Equal("/v1/mermaid-renders", request.RequestUri.AbsolutePath);
            Assert.Equal(HttpMethod.Post, request.Method);
            Assert.Equal("s1", request.Headers.GetValues("X-Session-ID").Single());
            Assert.Contains("flowchart LR", request.Content!.ReadAsStringAsync().GetAwaiter().GetResult());
            var content = new ByteArrayContent(png);
            content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("image/png");
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = content };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));

        Assert.Equal(png, await client.RenderMermaidAsync("flowchart LR"));
    }

    [Fact]
    public async Task MermaidPreviewRejectsOversizedPng()
    {
        var handler = new StubHandler((request, _) =>
        {
            if (request.RequestUri!.AbsolutePath == "/v1/sessions")
                return new HttpResponseMessage(HttpStatusCode.Created)
                {
                    Content = Json("""{"session_id":"s1","session_credential":"c1","expires_in_seconds":1800}"""),
                };
            var content = new ByteArrayContent(new byte[4_194_305]);
            content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("image/png");
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = content };
        });
        using var client = new RagApiClient("http://api:8000", "secret", new HttpClient(handler));

        await Assert.ThrowsAsync<RagApiException>(() => client.RenderMermaidAsync("flowchart LR"));
    }

    [Fact]
    public async Task MermaidPreviewAllowsRendererDeadlineWithDefaultHttpClient()
    {
        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        using var stop = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        var serving = ServeAsync();
        var port = ((IPEndPoint)listener.LocalEndpoint).Port;
        using var client = new RagApiClient($"http://127.0.0.1:{port}", "secret");
        try
        {
            Assert.Equal(MermaidPreviewTests.ValidPng(), await client.RenderMermaidAsync("graph TD"));
        }
        finally
        {
            stop.Cancel();
            await serving;
        }

        async Task ServeAsync()
        {
            try
            {
                for (var index = 0; index < 2; index++)
                {
                    using var connection = await listener.AcceptTcpClientAsync(stop.Token);
                    await using var stream = connection.GetStream();
                    var header = new List<byte>();
                    var buffer = new byte[1];
                    while (header.Count < 16_384)
                    {
                        if (await stream.ReadAsync(buffer, stop.Token) == 0)
                            throw new EndOfStreamException("Incomplete test request.");
                        header.Add(buffer[0]);
                        if (header.Count >= 4 &&
                            header.TakeLast(4).SequenceEqual("\r\n\r\n"u8.ToArray()))
                            break;
                    }
                    var contentLength = Encoding.ASCII.GetString(header.ToArray())
                        .Split("\r\n")
                        .Where(line => line.StartsWith("Content-Length:", StringComparison.OrdinalIgnoreCase))
                        .Select(line => int.Parse(line["Content-Length:".Length..].Trim()))
                        .SingleOrDefault();
                    var requestBody = new byte[contentLength];
                    await stream.ReadExactlyAsync(requestBody, stop.Token);
                    var body = index == 0
                        ? Encoding.UTF8.GetBytes("""{"session_id":"s","session_credential":"c","expires_in_seconds":1800}""")
                        : MermaidPreviewTests.ValidPng();
                    if (index == 1)
                        await Task.Delay(TimeSpan.FromMilliseconds(10_300), stop.Token);
                    var type = index == 0 ? "application/json" : "image/png";
                    var status = index == 0 ? "201 Created" : "200 OK";
                    var response = Encoding.ASCII.GetBytes(
                        $"HTTP/1.1 {status}\r\nContent-Type: {type}\r\n" +
                        $"Content-Length: {body.Length}\r\nConnection: close\r\n\r\n");
                    await stream.WriteAsync(response, stop.Token);
                    await stream.WriteAsync(body, stop.Token);
                }
            }
            catch (OperationCanceledException) when (stop.IsCancellationRequested)
            {
            }
        }
    }

    private static StringContent Json(string text) =>
        new(text, Encoding.UTF8, "application/json");

    private sealed class StubHandler(
        Func<HttpRequestMessage, CancellationToken, HttpResponseMessage> responder) :
        HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken) =>
            Task.FromResult(responder(request, cancellationToken));
    }

    private sealed class BlockingHandler(
        Func<HttpRequestMessage, CancellationToken, Task<HttpResponseMessage>> responder) :
        HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(
            HttpRequestMessage request,
            CancellationToken cancellationToken) =>
            responder(request, cancellationToken);
    }
}
