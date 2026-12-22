using System.Xml.Linq;
using Avalonia.Media;

namespace AvaloniaApp.Tests;

public sealed class IndexVisualContractTests
{
    [Fact]
    public void DisabledButtonStylesSpecifyReadableOpaqueColors()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        foreach (var selector in new[] { "Button:disabled", "Button:disabled /template/ ContentPresenter" })
        {
            var style = Assert.Single(document.Descendants(ui + "Style"),
                x => (string?)x.Attribute("Selector") == selector);
            var setters = style.Elements(ui + "Setter").ToDictionary(
                x => (string)x.Attribute("Property")!, x => (string)x.Attribute("Value")!);
            Assert.Equal("1", setters["Opacity"]);
            var foreground = Color.Parse(setters["Foreground"]);
            var background = Color.Parse(setters["Background"]);
            Assert.True(Contrast(foreground, background) >= 4.5);
        }
    }

    private static double Contrast(Color left, Color right)
    {
        static double Luminance(Color color)
        {
            static double Linear(byte channel)
            {
                var value = channel / 255.0;
                return value <= 0.04045 ? value / 12.92 : Math.Pow((value + 0.055) / 1.055, 2.4);
            }
            return 0.2126 * Linear(color.R) + 0.7152 * Linear(color.G) + 0.0722 * Linear(color.B);
        }
        var first = Luminance(left);
        var second = Luminance(right);
        return (Math.Max(first, second) + 0.05) / (Math.Min(first, second) + 0.05);
    }
}
