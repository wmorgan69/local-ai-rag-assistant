using System.Reflection;
using System.Text.Json;
using System.Xml.Linq;
using AvaloniaApp.ViewModels;

namespace AvaloniaApp.Tests;

public sealed class RepositorySelectorTests
{
    [Fact]
    public void RepositoryItemsExposeCompactReadinessAndSkipWarnings()
    {
        using var document = JsonDocument.Parse("""
          {"repositories":[
          {"id":"ready","label":"Ready repo","available":true,"index":{
            "state":"ready","current":true,"generation":"g","skipped_file_count":3,
            "skipped_files":["private.md: permission denied","image.png: binary content"],
            "skipped_files_truncated":true}},
          {"id":"stale","label":"Stale repo","available":true,"index":{
            "state":"stale","current":false,"generation":"old"}},
          {"id":"offline","label":"Offline repo","available":false,"index":{
            "state":"unavailable","current":false,"generation":null}},
          {"id":"building","label":"Building repo","available":true,"index":{
            "state":"indexing","current":false,"generation":null}}]}
          """);

        var repositories = PresentationContract.Repositories(document.RootElement);
        Assert.Equal("Ready", Property<string>(repositories[0], "ReadinessLabel"));
        Assert.Equal("Stale", Property<string>(repositories[1], "ReadinessLabel"));
        Assert.Equal("Unavailable", Property<string>(repositories[2], "ReadinessLabel"));
        Assert.Equal("Indexing", Property<string>(repositories[3], "ReadinessLabel"));
        Assert.Equal("3 skipped", Property<string>(repositories[0], "SkipBadge"));
        Assert.Contains("private.md: permission denied", Property<string>(repositories[0], "SkipDetails"));
        Assert.Contains("image.png: binary content", Property<string>(repositories[0], "SkipDetails"));
        Assert.Contains("truncated", Property<string>(repositories[0], "SkipDetails"),
            StringComparison.OrdinalIgnoreCase);
        Assert.Equal("", Property<string>(repositories[1], "SkipBadge"));
        Assert.Equal("", Property<string>(repositories[1], "SkipDetails"));
    }

    [Fact]
    public void SyntheticAllScopeUsesAggregateReadinessWithoutInventingSkipDetails()
    {
        var all = new RepositoryItem(
            "all", "All repositories", "All repositories require current indexes.",
            false, null, true);

        Assert.Equal("Multiple scopes", Property<string>(all, "ReadinessLabel"));
        Assert.Equal("", Property<string>(all, "SkipBadge"));
        Assert.Equal("", Property<string>(all, "SkipDetails"));

        var partial = all with { Available = false };
        Assert.Equal("Some unavailable", Property<string>(partial, "ReadinessLabel"));
        Assert.Equal("", Property<string>(partial, "SkipBadge"));
    }

    [Fact]
    public void AggregateScopePreservesPerRepositoryWarningsAndTruncation()
    {
        var first = new RepositoryItem("a", "Alpha", "Index: ready", true, "g", true,
            "ready", 2, "secret.cs: denied\nSkipped-file details were truncated by the API.", true);
        var second = new RepositoryItem("b", "Beta", "Index: stale", false, "g", true,
            "stale", 1, "binary.dat: unsupported");
        var all = RepositoryItem.All([first, second]);

        Assert.False(all.Ready);
        Assert.Equal("3 skipped", all.SkipBadge);
        Assert.Contains("Alpha", all.SkipDetails);
        Assert.Contains("secret.cs: denied", all.SkipDetails);
        Assert.Contains("truncated", all.SkipDetails);
        Assert.Contains("Beta", all.SkipDetails);
        Assert.Contains("binary.dat: unsupported", all.SkipDetails);
        Assert.Contains("Beta", all.Availability);
        Assert.Contains("stale", all.Availability, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public void SelectorOptionsAreLabelsOnlyAndSingleRepositoryIsNotSelectable()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        var selector = Assert.Single(document.Descendants(ui + "ComboBox"),
            e => (string?)e.Attribute("AutomationProperties.Name") == "Repository scope");
        Assert.Equal("{Binding CanSelectRepository}", (string?)selector.Attribute("IsEnabled"));
        var template = Assert.Single(selector.Descendants(ui + "DataTemplate"));
        var text = Assert.Single(template.Descendants(ui + "TextBlock"));
        Assert.Equal("{Binding Label}", (string?)text.Attribute("Text"));
    }

    [Fact]
    public void SelectorShowsReadinessAndKeepsBoundedSkipDetailsCollapsed()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        XNamespace x = "http://schemas.microsoft.com/winfx/2006/xaml";
        var readiness = Assert.Single(document.Descendants(ui + "TextBlock"),
            element => (string?)element.Attribute(x + "Name") == "RepositoryReadiness");
        Assert.Equal("{Binding SelectedRepository.ReadinessLabel}", (string?)readiness.Attribute("Text"));

        var skipped = Assert.Single(document.Descendants(ui + "Expander"),
            element => (string?)element.Attribute(x + "Name") == "SkippedFileDetails");
        Assert.Equal("False", (string?)skipped.Attribute("IsExpanded"));
        var detailScroll = Assert.Single(skipped.Descendants(ui + "ScrollViewer"));
        Assert.Equal("160", (string?)detailScroll.Attribute("MaxHeight"));
        Assert.Equal("Auto", (string?)detailScroll.Attribute("VerticalScrollBarVisibility"));
        Assert.Contains(document.Descendants(ui + "TextBlock"),
            element => (string?)element.Attribute("Text") == "{Binding SelectedRepository.SkipBadge}");
        Assert.Contains(document.Descendants(ui + "SelectableTextBlock"),
            element => (string?)element.Attribute("Text") == "{Binding SelectedRepository.SkipDetails}");
    }

    private static T Property<T>(RepositoryItem item, string name)
    {
        var property = typeof(RepositoryItem).GetProperty(name, BindingFlags.Public | BindingFlags.Instance);
        Assert.NotNull(property);
        return Assert.IsType<T>(property!.GetValue(item));
    }
}
