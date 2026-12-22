namespace AvaloniaApp.Api;

public static class CredentialLoader
{
    public static string LoadAvaloniaToken()
    {
        var path = Environment.GetEnvironmentVariable("RAG_API_TOKEN_FILE");
        if (string.IsNullOrWhiteSpace(path))
        {
            throw new RagApiException("RAG_API_TOKEN_FILE is required.");
        }
        var info = new FileInfo(path);
        if (!info.Exists)
        {
            throw new RagApiException("The Avalonia API credential file is unavailable.");
        }
        if (OperatingSystem.IsLinux())
        {
            var mode = info.UnixFileMode;
            if ((mode & (UnixFileMode.UserExecute | UnixFileMode.GroupRead |
                         UnixFileMode.GroupWrite | UnixFileMode.GroupExecute |
                         UnixFileMode.OtherRead | UnixFileMode.OtherWrite |
                         UnixFileMode.OtherExecute)) != 0)
            {
                throw new RagApiException("The Avalonia API credential file is insecure.");
            }
        }
        if (info.Length is <= 0 or > 1024)
        {
            throw new RagApiException("The Avalonia API credential file is invalid.");
        }
        var token = File.ReadAllText(path).Trim();
        if (token.Length is < 32 or > 512)
        {
            throw new RagApiException("The Avalonia API credential file is invalid.");
        }
        return token;
    }
}
