using System.Text.Json;
using System.Xml.Linq;

namespace AvaloniaApp.Tests;

public sealed class ProjectLockTests
{
    [Fact]
    public void LinuxRuntimeGraphIsLockedWithoutUnusedWebView()
    {
        var project = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "AvaloniaApp.csproj"));
        Assert.DoesNotContain(project.Descendants("PackageReference"),
            x => (string?)x.Attribute("Include") == "Avalonia.Controls.WebView");
        Assert.Contains("linux-x64", project.Descendants("RuntimeIdentifiers").Single().Value);
        Assert.Equal("false", project.Descendants("UseCurrentRuntimeIdentifier").Single().Value);

        using var document = JsonDocument.Parse(
            File.ReadAllText(Path.Combine(AppContext.BaseDirectory, "app.packages.lock.json")));
        var dependencies = document.RootElement.GetProperty("dependencies");
        Assert.DoesNotContain(dependencies.EnumerateObject(),
            graph => graph.Value.TryGetProperty("Avalonia.Controls.WebView", out _));
        Assert.True(dependencies.TryGetProperty("net11.0/linux-x64", out _));
    }
}
