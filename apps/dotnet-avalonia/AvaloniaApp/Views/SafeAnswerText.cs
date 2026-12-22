using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Documents;
using Avalonia.Media;

namespace AvaloniaApp.Views;

// Model output is never interpreted as XAML, HTML, an image, or a link.
public sealed class SafeAnswerText : SelectableTextBlock
{
    public static readonly StyledProperty<string?> MarkdownProperty =
        AvaloniaProperty.Register<SafeAnswerText, string?>(nameof(Markdown));

    public string? Markdown
    {
        get => GetValue(MarkdownProperty);
        set => SetValue(MarkdownProperty, value);
    }

    protected override void OnPropertyChanged(AvaloniaPropertyChangedEventArgs change)
    {
        base.OnPropertyChanged(change);
        if (change.Property == MarkdownProperty) Render(Markdown ?? "");
    }

    private void Render(string text)
    {
        var inlines = new InlineCollection();
        var fenced = false;
        var lines = text.Replace("\r\n", "\n", StringComparison.Ordinal).Split('\n');
        for (var lineNumber = 0; lineNumber < lines.Length; lineNumber++)
        {
            var line = lines[lineNumber];
            if (line.StartsWith("```", StringComparison.Ordinal))
            {
                fenced = !fenced;
            }
            else if (fenced)
            {
                inlines.Add(new Run(line) { FontFamily = FontFamily.Parse("monospace") });
            }
            else
            {
                var heading = 0;
                while (heading < line.Length && heading < 6 && line[heading] == '#') heading++;
                var isHeading = heading > 0 && heading < line.Length && line[heading] == ' ';
                if (isHeading) line = line[(heading + 1)..];
                if (line.StartsWith("- ", StringComparison.Ordinal) || line.StartsWith("* ", StringComparison.Ordinal))
                    line = "• " + line[2..];
                AddInlineText(inlines, line, isHeading);
            }
            if (lineNumber < lines.Length - 1) inlines.Add(new Run("\n"));
        }
        Inlines = inlines;
    }

    private static void AddInlineText(InlineCollection inlines, string text, bool heading)
    {
        var index = 0;
        var plainStart = 0;
        while (index < text.Length)
        {
            var delimiter = text.AsSpan(index).StartsWith("**") ? "**" :
                text[index] == '`' ? "`" : text[index] == '*' ? "*" : null;
            if (delimiter is null) { index++; continue; }
            var end = text.IndexOf(delimiter, index + delimiter.Length, StringComparison.Ordinal);
            if (end <= index + delimiter.Length) { index += delimiter.Length; continue; }
            if (index > plainStart) AddRun(inlines, text[plainStart..index], heading, false, false);
            AddRun(inlines, text[(index + delimiter.Length)..end],
                heading || delimiter == "**", delimiter == "*", delimiter == "`");
            index = end + delimiter.Length;
            plainStart = index;
        }
        if (plainStart < text.Length) AddRun(inlines, text[plainStart..], heading, false, false);
    }

    private static void AddRun(InlineCollection inlines, string text, bool bold, bool italic, bool code)
    {
        var run = new Run(text);
        if (bold) run.FontWeight = FontWeight.Bold;
        if (italic) run.FontStyle = FontStyle.Italic;
        if (code) run.FontFamily = FontFamily.Parse("monospace");
        inlines.Add(run);
    }
}
