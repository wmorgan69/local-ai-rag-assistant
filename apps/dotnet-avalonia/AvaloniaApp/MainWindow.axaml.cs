using Avalonia.Controls;
using AvaloniaApp.ViewModels;
using AvaloniaApp.Views;

namespace AvaloniaApp;

public partial class MainWindow : Window
{
    public MainWindow()
    {
        InitializeComponent();
        DataContext = new MainViewModel();
        SizeChanged += (_, e) => UpdateLayout(e.NewSize.Width);
        UpdateLayout(Bounds.Width);
        Closed += (_, _) => (DataContext as MainViewModel)?.Dispose();
    }

    private void UpdateLayout(double width) =>
        ResponsiveLayout.Apply(ContentGrid, Sidebar, MainPanel, QuestionGrid, QuestionInput, AskButton, width);
}
