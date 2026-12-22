using System.Collections.Concurrent;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;

namespace AvaloniaApp.Api;

public sealed class RagApiException : Exception
{
    public RagApiException(string message, string? code = null, int? status = null)
        : base(message)
    {
        Code = code;
        Status = status;
    }

    public string? Code { get; }
    public int? Status { get; }
}

public sealed class RagApiClient : IDisposable
{
    private const int MaxRequestBytes = 64 * 1024;
    private const int MaxResponseBytes = 1024 * 1024;
    private const int MaxIdempotencyKeyLength = 256;
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = false,
    };

    private readonly HttpClient _http;
    private readonly string _token;
    private readonly string _baseUrl;
    private readonly ConcurrentDictionary<string, string> _jobSessions =
        new(StringComparer.Ordinal);
    private readonly ConcurrentDictionary<string, string> _idempotencySessions =
        new(StringComparer.Ordinal);
    private readonly SemaphoreSlim _sessionGate = new(1, 1);
    private SessionResponse? _session;

    public RagApiClient(string baseUrl, string token, HttpClient? httpClient = null)
    {
        if (!Uri.TryCreate(baseUrl.TrimEnd('/'), UriKind.Absolute, out var uri) ||
            (uri.Scheme != Uri.UriSchemeHttp && uri.Scheme != Uri.UriSchemeHttps))
        {
            throw new RagApiException("RAG_API_URL must be an HTTP or HTTPS URL.");
        }
        if (string.IsNullOrWhiteSpace(token))
        {
            throw new RagApiException("A dedicated Avalonia API credential is required.");
        }

        _baseUrl = uri.AbsoluteUri.TrimEnd('/');
        _token = token;
        _http = httpClient ?? new HttpClient(new SocketsHttpHandler
        {
            UseProxy = false,
            AllowAutoRedirect = false,
        })
        {
            Timeout = TimeSpan.FromSeconds(15),
        };
    }

    public string? SessionId => Volatile.Read(ref _session)?.SessionId;
    public string? SessionCredential => Volatile.Read(ref _session)?.SessionCredential;

    public async Task<SessionResponse> CreateSessionAsync(
        CancellationToken cancellationToken = default)
    {
        await _sessionGate.WaitAsync(cancellationToken).ConfigureAwait(false);
        try
        {
            return await CreateSessionCoreAsync(cancellationToken).ConfigureAwait(false);
        }
        finally
        {
            _sessionGate.Release();
        }
    }

    private async Task<SessionResponse> CreateSessionCoreAsync(CancellationToken cancellationToken)
    {
        using var response = await SendAsync(
            HttpMethod.Post,
            "/v1/sessions",
            null,
            session: false,
            cancellationToken: cancellationToken).ConfigureAwait(false);
        var body = await ReadResponseAsync(response, cancellationToken).ConfigureAwait(false);
        if ((int)response.StatusCode != 201)
        {
            throw Error(body, (int)response.StatusCode);
        }

        var session = Deserialize<SessionResponse>(body);
        if (!session.IsValid)
        {
            throw new RagApiException("The RAG API returned an invalid session.");
        }
        Volatile.Write(ref _session, session);
        return session;
    }

    public async Task EnsureSessionAsync(CancellationToken cancellationToken = default)
    {
        if (Volatile.Read(ref _session) is null)
        {
            await _sessionGate.WaitAsync(cancellationToken).ConfigureAwait(false);
            try
            {
                if (Volatile.Read(ref _session) is null)
                    await CreateSessionCoreAsync(cancellationToken).ConfigureAwait(false);
            }
            finally
            {
                _sessionGate.Release();
            }
        }
    }

    public async Task<JsonElement> RepositoriesAsync(
        CancellationToken cancellationToken = default) =>
        await GetObjectAsync("/v1/repositories", cancellationToken).ConfigureAwait(false);

    public async Task<JsonElement> ModelsAsync(
        CancellationToken cancellationToken = default) =>
        await GetObjectAsync("/v1/models", cancellationToken).ConfigureAwait(false);

    public async Task<byte[]> RenderMermaidAsync(
        string source,
        CancellationToken cancellationToken = default)
    {
        await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
        using var response = await SendAsync(
            HttpMethod.Post,
            "/v1/mermaid-renders",
            new { source },
            session: true,
            cancellationToken: cancellationToken).ConfigureAwait(false);
        if ((int)response.StatusCode != 200)
        {
            var error = await ReadResponseAsync(response, cancellationToken).ConfigureAwait(false);
            throw Error(error, (int)response.StatusCode);
        }
        if (response.Content.Headers.ContentType?.MediaType != "image/png")
            throw new RagApiException("The RAG API returned an invalid preview type.");
        if (response.Content.Headers.ContentLength > MermaidPngValidator.MaximumResponseBytes)
            throw new RagApiException("The Mermaid preview exceeds 4 MiB.");

        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(10));
        try
        {
            await using var stream = await response.Content.ReadAsStreamAsync(deadline.Token)
                .ConfigureAwait(false);
            using var memory = new MemoryStream();
            var buffer = new byte[16 * 1024];
            int read;
            while ((read = await stream.ReadAsync(buffer, deadline.Token).ConfigureAwait(false)) > 0)
            {
                if (memory.Length + read > MermaidPngValidator.MaximumResponseBytes)
                    throw new RagApiException("The Mermaid preview exceeds 4 MiB.");
                await memory.WriteAsync(buffer.AsMemory(0, read), deadline.Token).ConfigureAwait(false);
            }
            var png = memory.ToArray();
            MermaidPngValidator.Validate(png);
            return png;
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            throw new RagApiException("The Mermaid preview timed out.", "transport_error");
        }
        catch (Exception exception) when (exception is IOException or HttpRequestException)
        {
            throw new RagApiException("Could not read the Mermaid preview.", "transport_error");
        }
    }

    public async Task<JsonElement> RecheckModelsAsync(
        CancellationToken cancellationToken = default)
    {
        await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
        return await PostObjectAsync("/v1/model-checks", null, cancellationToken)
            .ConfigureAwait(false);
    }

    public async Task<JobResponse> SubmitModelLoadAsync(
        string model,
        string? idempotencyKey = null,
        CancellationToken cancellationToken = default)
    {
        await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
        return await SubmitJobAsync(
            "model-load",
            "/v1/model-load-jobs",
            new { model },
            idempotencyKey,
            cancellationToken).ConfigureAwait(false);
    }

    public async Task<JobResponse> SubmitIndexBuildAsync(
        string repositoryId,
        string? idempotencyKey = null,
        CancellationToken cancellationToken = default)
    {
        await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
        return await SubmitJobAsync(
            "index-build",
            $"/v1/repositories/{Uri.EscapeDataString(repositoryId)}/index-jobs",
            null,
            idempotencyKey,
            cancellationToken).ConfigureAwait(false);
    }

    public async Task<JobResponse> SubmitAnswerAsync(
        string question,
        string repositoryScope,
        string model,
        string method,
        string? idempotencyKey = null,
        CancellationToken cancellationToken = default)
    {
        await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
        return await SubmitJobAsync(
            "answer",
            "/v1/answer-jobs",
            new { question, repository_scope = repositoryScope, model, method },
            idempotencyKey,
            cancellationToken).ConfigureAwait(false);
    }

    public async Task<JobResponse> GetJobAsync(
        string jobId,
        CancellationToken cancellationToken = default)
    {
        EnsureJobSession(jobId, Volatile.Read(ref _session));
        await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
        var owner = Volatile.Read(ref _session);
        EnsureJobSession(jobId, owner);
        using var response = await SendAsync(
            HttpMethod.Get,
            $"/v1/jobs/{Uri.EscapeDataString(jobId)}",
            null,
            session: true,
            boundSession: owner,
            cancellationToken: cancellationToken).ConfigureAwait(false);
        var body = await ReadResponseAsync(response, cancellationToken).ConfigureAwait(false);
        if ((int)response.StatusCode != 200)
        {
            throw Error(body, (int)response.StatusCode);
        }
        return Deserialize<JobResponse>(body);
    }

    public async Task<JobResponse> CancelJobAsync(
        string jobId,
        CancellationToken cancellationToken = default)
    {
        EnsureJobSession(jobId, Volatile.Read(ref _session));
        await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
        var owner = Volatile.Read(ref _session);
        EnsureJobSession(jobId, owner);
        using var response = await SendAsync(
            HttpMethod.Post,
            $"/v1/jobs/{Uri.EscapeDataString(jobId)}/cancel",
            null,
            session: true,
            boundSession: owner,
            cancellationToken: cancellationToken).ConfigureAwait(false);
        var body = await ReadResponseAsync(response, cancellationToken).ConfigureAwait(false);
        if ((int)response.StatusCode != 200)
        {
            throw Error(body, (int)response.StatusCode);
        }
        return Deserialize<JobResponse>(body);
    }

    public async Task<bool> IndexBuildActiveAsync(
        CancellationToken cancellationToken = default)
    {
        var body = await GetObjectAsync("/v1/index-build-status", cancellationToken)
            .ConfigureAwait(false);
        return body.GetProperty("index_build_active").GetBoolean();
    }

    public async Task<JsonElement> IndexSnapshotAsync(
        CancellationToken cancellationToken = default) =>
        await GetObjectAsync("/v1/index-snapshot-status", cancellationToken)
            .ConfigureAwait(false);

    private async Task<JobResponse> SubmitJobAsync(
        string operation,
        string path,
        object? payload,
        string? idempotencyKey,
        CancellationToken cancellationToken)
    {
        var owner = Volatile.Read(ref _session);
        if (owner is null)
            throw new RagApiException("Create an API session before using RAG operations.");
        var callerProvidedKey = idempotencyKey is not null;
        idempotencyKey ??= Guid.NewGuid().ToString("N");
        if (idempotencyKey.Length is 0 or > MaxIdempotencyKeyLength ||
            idempotencyKey.Any(char.IsControl))
        {
            throw new RagApiException("The idempotency key must be 1–256 printable characters.");
        }
        if (callerProvidedKey)
        {
            var ownerSession = _idempotencySessions.GetOrAdd(idempotencyKey, owner.SessionId);
            if (!string.Equals(ownerSession, owner.SessionId, StringComparison.Ordinal))
                throw new RagApiException(
                    "The operation belongs to an expired API session and cannot be retried safely.",
                    "idempotency_session_expired");
        }

        using var response = await SendAsync(
            HttpMethod.Post,
            path,
            payload,
            session: true,
            boundSession: owner,
            idempotencyKey: idempotencyKey,
            cancellationToken: cancellationToken).ConfigureAwait(false);
        JsonElement body;
        try
        {
            body = await ReadResponseAsync(response, cancellationToken).ConfigureAwait(false);
        }
        catch (RagApiException)
        {
            throw new RagApiException("The submission outcome is unknown.", "uncertain_submission");
        }
        if ((int)response.StatusCode is not (200 or 202))
        {
            if ((int)response.StatusCode >= 500)
                throw new RagApiException("The submission outcome is unknown.", "uncertain_submission");
            throw Error(body, (int)response.StatusCode);
        }
        JobResponse job;
        try
        {
            job = Deserialize<JobResponse>(body);
        }
        catch (RagApiException)
        {
            throw new RagApiException("The submission outcome is unknown.", "uncertain_submission");
        }
        if (string.IsNullOrWhiteSpace(job.Id))
        {
            throw new RagApiException("The submission outcome is unknown.", "uncertain_submission");
        }
        _jobSessions[job.Id] = owner.SessionId;
        return job;
    }

    private void EnsureJobSession(string jobId, SessionResponse? session)
    {
        if (_jobSessions.TryGetValue(jobId, out var ownerSession) &&
            !string.Equals(ownerSession, session?.SessionId, StringComparison.Ordinal))
        {
            throw new RagApiException(
                "The job belongs to an expired API session and cannot be recovered.",
                "job_session_expired");
        }
    }

    private async Task<JsonElement> GetObjectAsync(
        string path,
        CancellationToken cancellationToken)
    {
        await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
        using var response = await SendAsync(
            HttpMethod.Get,
            path,
            null,
            session: true,
            cancellationToken: cancellationToken).ConfigureAwait(false);
        var body = await ReadResponseAsync(response, cancellationToken).ConfigureAwait(false);
        if ((int)response.StatusCode != 200)
        {
            throw Error(body, (int)response.StatusCode);
        }
        using var document = JsonDocument.Parse(body.GetRawText(), new JsonDocumentOptions
        {
            MaxDepth = 16,
        });
        return document.RootElement.Clone();
    }

    private async Task<JsonElement> PostObjectAsync(
        string path,
        object? payload,
        CancellationToken cancellationToken)
    {
        using var response = await SendAsync(
            HttpMethod.Post,
            path,
            payload,
            session: true,
            cancellationToken: cancellationToken).ConfigureAwait(false);
        var body = await ReadResponseAsync(response, cancellationToken).ConfigureAwait(false);
        if ((int)response.StatusCode != 200)
        {
            throw Error(body, (int)response.StatusCode);
        }
        using var document = JsonDocument.Parse(body.GetRawText(), new JsonDocumentOptions
        {
            MaxDepth = 16,
        });
        return document.RootElement.Clone();
    }

    private async Task<HttpResponseMessage> SendAsync(
        HttpMethod method,
        string path,
        object? payload,
        bool session,
        string? idempotencyKey = null,
        CancellationToken cancellationToken = default,
        bool sessionRetry = false,
        SessionResponse? boundSession = null)
    {
        using var request = new HttpRequestMessage(method, _baseUrl + path);
        request.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
        request.Headers.Authorization = new AuthenticationHeaderValue("Bearer", _token);
        var requestSession = session ? boundSession ?? Volatile.Read(ref _session) : null;
        if (session)
        {
            if (requestSession is null)
            {
                throw new RagApiException("Create an API session before using RAG operations.");
            }
            request.Headers.Add("X-Session-ID", requestSession.SessionId);
            request.Headers.Add("X-Session-Credential", requestSession.SessionCredential);
        }
        if (idempotencyKey is not null)
        {
            request.Headers.Add("Idempotency-Key", idempotencyKey);
        }
        if (payload is not null)
        {
            var json = JsonSerializer.SerializeToUtf8Bytes(payload);
            if (json.Length > MaxRequestBytes)
            {
                throw new RagApiException("The RAG API request exceeds 64 KiB.");
            }
            request.Content = new ByteArrayContent(json);
            request.Content.Headers.ContentType = new MediaTypeHeaderValue("application/json")
            {
                CharSet = Encoding.UTF8.WebName,
            };
        }

        try
        {
            using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
            deadline.CancelAfter(TimeSpan.FromSeconds(
                path == "/v1/mermaid-renders" ? 15 : 10));
            var response = await _http.SendAsync(
                request,
                HttpCompletionOption.ResponseHeadersRead,
                deadline.Token).ConfigureAwait(false);
            if (session && (int)response.StatusCode == 403)
            {
                var errorBody = await ReadResponseAsync(response, cancellationToken)
                    .ConfigureAwait(false);
                if (errorBody.TryGetProperty("error", out var error) &&
                    error.TryGetProperty("code", out var code) &&
                    code.GetString() == "invalid_session_credential")
                {
                    var replaced = Interlocked.CompareExchange(ref _session, null, requestSession);
                    var canRetry = method == HttpMethod.Get &&
                        !path.StartsWith("/v1/jobs/", StringComparison.Ordinal);
                    if (sessionRetry || !canRetry || !ReferenceEquals(replaced, requestSession))
                    {
                        var errorException = Error(errorBody, (int)response.StatusCode);
                        response.Dispose();
                        throw errorException;
                    }
                    response.Dispose();
                    await EnsureSessionAsync(cancellationToken).ConfigureAwait(false);
                    return await SendAsync(
                        method,
                        path,
                        payload,
                        session,
                        idempotencyKey,
                        cancellationToken,
                        sessionRetry: true).ConfigureAwait(false);
                }
            }
            return response;
        }
        catch (RagApiException)
        {
            throw;
        }
        catch (OperationCanceledException) when (cancellationToken.IsCancellationRequested)
        {
            throw;
        }
        catch (Exception ex)
        {
            throw new RagApiException($"Could not reach the RAG API: {ex.Message}", "transport_error");
        }
    }

    private static async Task<JsonElement> ReadResponseAsync(
        HttpResponseMessage response,
        CancellationToken cancellationToken)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        deadline.CancelAfter(TimeSpan.FromSeconds(10));
        try
        {
            return await ReadResponseCoreAsync(response, deadline.Token).ConfigureAwait(false);
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            throw new RagApiException("The RAG API response timed out.", "transport_error");
        }
        catch (Exception ex) when (ex is IOException or HttpRequestException)
        {
            throw new RagApiException("Could not read the RAG API response.", "transport_error");
        }
    }

    private static async Task<JsonElement> ReadResponseCoreAsync(
        HttpResponseMessage response,
        CancellationToken cancellationToken)
    {
        var contentLength = response.Content.Headers.ContentLength;
        if (contentLength > MaxResponseBytes)
        {
            throw new RagApiException("The RAG API response exceeds 1 MiB.");
        }

        await using var stream = await response.Content.ReadAsStreamAsync(cancellationToken)
            .ConfigureAwait(false);
        using var memory = new MemoryStream();
        var buffer = new byte[16 * 1024];
        int read;
        while ((read = await stream.ReadAsync(buffer, cancellationToken).ConfigureAwait(false)) > 0)
        {
            if (memory.Length + read > MaxResponseBytes)
            {
                throw new RagApiException("The RAG API response exceeds 1 MiB.");
            }
            await memory.WriteAsync(buffer.AsMemory(0, read), cancellationToken)
                .ConfigureAwait(false);
        }

        try
        {
            using var document = JsonDocument.Parse(
                memory.ToArray(),
                new JsonDocumentOptions { AllowTrailingCommas = false, MaxDepth = 16 });
            if (document.RootElement.ValueKind != JsonValueKind.Object)
            {
                throw new RagApiException("The RAG API returned an invalid response.");
            }
            RejectDuplicateProperties(document.RootElement);
            return document.RootElement.Clone();
        }
        catch (JsonException)
        {
            throw new RagApiException("The RAG API returned invalid JSON.");
        }
    }

    private static void RejectDuplicateProperties(JsonElement element)
    {
        if (element.ValueKind == JsonValueKind.Object)
        {
            var seen = new HashSet<string>(StringComparer.Ordinal);
            foreach (var property in element.EnumerateObject())
            {
                if (!seen.Add(property.Name))
                    throw new RagApiException("The RAG API returned invalid JSON.");
                RejectDuplicateProperties(property.Value);
            }
        }
        else if (element.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in element.EnumerateArray()) RejectDuplicateProperties(item);
        }
    }

    private static T Deserialize<T>(JsonElement body)
    {
        try
        {
            var value = body.Deserialize<T>(JsonOptions);
            return value ?? throw new RagApiException("The RAG API returned an invalid response.");
        }
        catch (JsonException)
        {
            throw new RagApiException("The RAG API returned an invalid response.");
        }
    }

    private static RagApiException Error(JsonElement body, int status)
    {
        if (body.TryGetProperty("error", out var error) &&
            error.ValueKind == JsonValueKind.Object)
        {
            var code = error.TryGetProperty("code", out var codeElement)
                ? codeElement.GetString()
                : null;
            var message = error.TryGetProperty("message", out var messageElement)
                ? messageElement.GetString()
                : "The RAG API request failed.";
            return new RagApiException($"{code}: {message}", code, status);
        }
        return new RagApiException("The RAG API request failed.", "api_error", status);
    }

    public void Dispose()
    {
        _http.Dispose();
    }
}
