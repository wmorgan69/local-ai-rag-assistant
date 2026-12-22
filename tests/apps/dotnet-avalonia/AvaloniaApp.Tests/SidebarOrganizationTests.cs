using System.Xml.Linq;

namespace AvaloniaApp.Tests;

public sealed class SidebarOrganizationTests
{
    [Fact]
    public void RepositoryKeepsIndexSummaryWhileSkippedDetailsBelongToIndex()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        XNamespace x = "http://schemas.microsoft.com/winfx/2006/xaml";
        var repository = FindSection(document, ui, x, "RepositorySection");
        var index = FindSection(document, ui, x, "IndexSection");
        var skipped = Assert.Single(document.Descendants(ui + "Expander"),
            e => (string?)e.Attribute(x + "Name") == "SkippedFileDetails");

        Assert.Contains(repository.Descendants(ui + "SelectableTextBlock"),
            e => (string?)e.Attribute("Text") == "{Binding IndexStatus}");
        Assert.Contains(repository.Descendants(ui + "TextBlock"),
            e => (string?)e.Attribute("Text") == "{Binding SelectedRepository.SkipBadge}");
        Assert.Contains(index.Descendants(), e => ReferenceEquals(e, skipped));
        Assert.DoesNotContain(repository.Descendants(), e => ReferenceEquals(e, skipped));

        var skippedScroll = Assert.Single(skipped.Descendants(ui + "ScrollViewer"));
        Assert.Equal("160", (string?)skippedScroll.Attribute("MaxHeight"));
        Assert.Equal("False", (string?)skipped.Attribute("IsExpanded"));
        Assert.Contains(skipped.Descendants(ui + "SelectableTextBlock"),
            e => (string?)e.Attribute("Text") == "{Binding SelectedRepository.SkipDetails}");
    }

    [Fact]
    public void SidebarKeepsRepositoryModelSearchAndIndexInReadingOrder()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        XNamespace x = "http://schemas.microsoft.com/winfx/2006/xaml";
        var sidebarContent = Assert.Single(document.Descendants(ui + "StackPanel"),
            e => (string?)e.Attribute(x + "Name") == "SidebarContent");

        var sections = sidebarContent.Elements(ui + "StackPanel")
            .Select(e => (string?)e.Attribute(x + "Name"))
            .ToArray();

        Assert.Equal(
            new[] { "RepositorySection", "ModelSection", "SearchSection", "IndexSection" },
            sections);
    }

    private static XElement FindSection(
        XDocument document, XNamespace ui, XNamespace x, string name) =>
        Assert.Single(document.Descendants(ui + "StackPanel"),
            e => (string?)e.Attribute(x + "Name") == name);
}
