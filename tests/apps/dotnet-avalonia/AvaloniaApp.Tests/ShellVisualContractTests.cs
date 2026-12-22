using System.Xml.Linq;

namespace AvaloniaApp.Tests;

public sealed class ShellVisualContractTests
{
    [Fact]
    public void HeaderOffersAccessibleLocalActionsAndNoNavigation()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        XNamespace x = "http://schemas.microsoft.com/winfx/2006/xaml";
        var menu = Assert.Single(document.Descendants(ui + "Button"),
            e => (string?)e.Attribute(x + "Name") == "AppMenuButton");
        Assert.False(string.IsNullOrWhiteSpace((string?)menu.Attribute("AutomationProperties.Name")));
        var labels = menu.Descendants(ui + "MenuItem").Select(e => (string?)e.Attribute("Header")).ToArray();
        Assert.Equal(new[] { "Retry API connection", "Connection details", "Help", "About" }, labels);
        Assert.DoesNotContain(document.Descendants(), e => e.Attribute("NavigateUri") is not null);
    }

    [Fact]
    public void QuestionRetainsAccessibleMultilineLimitAndVectorActions()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        XNamespace x = "http://schemas.microsoft.com/winfx/2006/xaml";
        var input = Assert.Single(document.Descendants(ui + "TextBox"),
            e => (string?)e.Attribute(x + "Name") == "QuestionInput");
        Assert.Equal("True", (string?)input.Attribute("AcceptsReturn"));
        Assert.Equal("2000", (string?)input.Attribute("MaxLength"));
        Assert.Equal("Question", (string?)input.Attribute("AutomationProperties.Name"));
        var ask = Assert.Single(document.Descendants(ui + "Button"),
            e => (string?)e.Attribute(x + "Name") == "AskButton");
        Assert.Equal("{Binding AskButtonText}", (string?)ask.Attribute("AutomationProperties.Name"));
        Assert.Equal(2, ask.Descendants(ui + "PathIcon").Count());
        Assert.NotEmpty(input.Ancestors(ui + "Border"));
    }
}
