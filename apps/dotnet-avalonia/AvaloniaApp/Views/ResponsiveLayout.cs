using Avalonia;
using Avalonia.Controls;

namespace AvaloniaApp.Views;

public static class ResponsiveLayout
{
    public static void Apply(
        Grid content, Control sidebar, Control main, Grid form,
        Control question, Control ask, double width)
    {
        var narrow = width < 850;

        content.ColumnDefinitions = new ColumnDefinitions(narrow ? "*" : "320,*");
        content.RowDefinitions = new RowDefinitions(narrow ? "Auto,Auto" : "Auto");
        Grid.SetRow(sidebar, 0);
        Grid.SetColumn(sidebar, 0);
        Grid.SetRow(main, narrow ? 1 : 0);
        Grid.SetColumn(main, narrow ? 0 : 1);
        main.Margin = narrow ? new Thickness(0, 16, 0, 0) : new Thickness(16, 0, 0, 0);

        form.ColumnDefinitions = new ColumnDefinitions(narrow ? "*" : "*,Auto");
        form.RowDefinitions = new RowDefinitions(narrow ? "Auto,Auto" : "Auto");
        Grid.SetRow(question, 0);
        Grid.SetColumn(question, 0);
        Grid.SetRow(ask, narrow ? 1 : 0);
        Grid.SetColumn(ask, narrow ? 0 : 1);
        ask.Margin = narrow ? new Thickness(0, 8, 0, 0) : new Thickness(10, 0, 0, 0);
    }
}
