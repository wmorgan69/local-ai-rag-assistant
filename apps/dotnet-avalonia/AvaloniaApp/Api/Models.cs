using System.Text.Json.Serialization;

namespace AvaloniaApp.Api;

public sealed record SessionResponse(
    [property: JsonPropertyName("session_id")]
    string SessionId,
    [property: JsonPropertyName("session_credential")]
    string SessionCredential,
    [property: JsonPropertyName("expires_in_seconds")]
    int ExpiresInSeconds)
{
    public bool IsValid =>
        !string.IsNullOrWhiteSpace(SessionId) &&
        !string.IsNullOrWhiteSpace(SessionCredential) &&
        ExpiresInSeconds > 0;
}

public sealed record JobResponse(
    string Id,
    string Operation,
    string State,
    Dictionary<string, object?>? Progress,
    Dictionary<string, object?>? Result,
    Dictionary<string, object?>? Error,
    [property: JsonPropertyName("retained_until")]
    string? RetainedUntil);

public sealed record RepositoryResponse(
    string RepositoriesJson);

public sealed record ApiEnvelope(string? Code, string Message);
