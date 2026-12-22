using Avalonia.Controls;
using AvaloniaApp.Views;

namespace AvaloniaApp.Tests;

public sealed class LayoutResponsiveTests
{
    [Theory]
    [InlineData(849, 1, 0, 1, 0)]
    [InlineData(850, 0, 1, 0, 1)]
    public void LayoutKeepsControlsInReadingOrderAtBreakpoint(
        double width, int mainRow, int mainColumn, int askRow, int askColumn)
    {
        var content = new Grid();
        var sidebar = new Border();
        var main = new Border();
        var form = new Grid();
        var question = new TextBox();
        var ask = new Button();

        ResponsiveLayout.Apply(content, sidebar, main, form, question, ask, width);

        Assert.Equal(0, Grid.GetRow(sidebar));
        Assert.Equal(0, Grid.GetColumn(sidebar));
        Assert.Equal(mainRow, Grid.GetRow(main));
        Assert.Equal(mainColumn, Grid.GetColumn(main));
        Assert.Equal(0, Grid.GetRow(question));
        Assert.Equal(0, Grid.GetColumn(question));
        Assert.Equal(askRow, Grid.GetRow(ask));
        Assert.Equal(askColumn, Grid.GetColumn(ask));
    }

    [Fact]
    public void LayoutCanSwitchFromWideToNarrowAndBack()
    {
        var content = new Grid();
        var sidebar = new Border();
        var main = new Border();
        var form = new Grid();
        var question = new TextBox();
        var ask = new Button();

        ResponsiveLayout.Apply(content, sidebar, main, form, question, ask, 1200);
        ResponsiveLayout.Apply(content, sidebar, main, form, question, ask, 640);
        Assert.Equal(1, Grid.GetRow(main));
        Assert.Single(content.ColumnDefinitions);
        Assert.Equal(1, Grid.GetRow(ask));
        Assert.Single(form.ColumnDefinitions);

        ResponsiveLayout.Apply(content, sidebar, main, form, question, ask, 1200);
        Assert.Equal(1, Grid.GetColumn(main));
        Assert.Equal(2, content.ColumnDefinitions.Count);
        Assert.Equal(1, Grid.GetColumn(ask));
        Assert.Equal(2, form.ColumnDefinitions.Count);
    }
}
