using System.Globalization;
using System.Text.Json;
using AvaloniaApp.Api;

namespace AvaloniaApp.ViewModels;

internal static class AnswerFormatting
{
    private static JsonElement Property(JsonElement value, string name) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var item) ? item : default;

    private static string Text(JsonElement value) =>
        value.ValueKind == JsonValueKind.String ? value.GetString() ?? "" : "";

    private static string List(JsonElement value) => value.ValueKind == JsonValueKind.Array
        ? string.Join("; ", value.EnumerateArray().Where(x => x.ValueKind == JsonValueKind.String).Select(Text))
        : "";

    public static string Progress(JobResponse job, bool iterative)
    {
        var progress = JsonSerializer.SerializeToElement(job.Progress);
        var phase = Text(Property(progress, "phase"));
        if (string.IsNullOrWhiteSpace(phase)) phase = job.State;
        var elapsed = Property(progress, "elapsed");
        var result = $"Answering question · {phase}";
        if (elapsed.ValueKind == JsonValueKind.Number && elapsed.TryGetDouble(out var seconds) &&
            double.IsFinite(seconds) && seconds >= 0)
            result += $" · {seconds.ToString("F1", CultureInfo.InvariantCulture)}s";
        var details = Property(progress, "details");
        var calls = Property(details, "model_calls");
        var rounds = Property(details, "rounds");
        var stage = Text(Property(details, "stage"));
        var iterativeParts = new List<string>();
        if (calls.TryGetInt32Safe(out var count)) iterativeParts.Add($"Model calls: {count}");
        if (rounds.ValueKind == JsonValueKind.Array) iterativeParts.Add($"Literal searches: {rounds.GetArrayLength()}");
        if (!string.IsNullOrWhiteSpace(stage)) iterativeParts.Add(stage);
        if (iterative && iterativeParts.Count > 0)
            result += "\nIterative · " + string.Join(" · ", iterativeParts);
        return result;
    }

    private static bool TryGetInt32Safe(this JsonElement value, out int result)
    {
        result = 0;
        return value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out result) && result >= 0;
    }

    public static string Details(JsonElement root)
    {
        var details = Property(root, "details");
        var lines = new List<string> { "Literal matches and model assessments do not prove support." };
        void Add(string label, string value)
        {
            if (!string.IsNullOrWhiteSpace(value)) lines.Add($"{label}: {value}");
        }
        Add("Stage", Text(Property(details, "stage")));
        Add("Looking for (model interpretation)", Text(Property(details, "objective")));
        Add("Search targets (model interpretation)", List(Property(details, "required")));
        Add("Distinctions (model interpretation)", List(Property(details, "distinctions")));
        var gaps = Property(details, "gaps");
        if (gaps.ValueKind == JsonValueKind.Array)
            Add("Outstanding evidence (model interpretation)", List(gaps) is { Length: > 0 } g ? g : "none");
        var rounds = Property(details, "rounds");
        if (rounds.ValueKind == JsonValueKind.Array)
            foreach (var round in rounds.EnumerateArray())
                if (round.ValueKind == JsonValueKind.Array && round.GetArrayLength() >= 2)
                    Add($"Iterative round {round[0]}", List(round[1]) is { Length: > 0 } terms ? terms : "no usable model terms");
        var assessments = Property(details, "candidate_assessments");
        if (assessments.ValueKind == JsonValueKind.Array)
            foreach (var assessment in assessments.EnumerateArray())
            {
                var supports = Property(assessment, "supports");
                var selection = supports.ValueKind == JsonValueKind.True ? "cited" :
                    supports.ValueKind == JsonValueKind.False ? "not cited" : "selection unknown";
                Add($"Model selection · source [{Property(assessment, "source")}] · {selection}",
                    Text(Property(assessment, "reason")));
                var quotes = List(Property(assessment, "quotes"));
                Add("Exact quotation found in cited excerpt; relevance unverified", quotes);
            }
        var evidence = Property(root, "evidence_numbers");
        if (evidence.ValueKind == JsonValueKind.Array)
            Add("Model-selected sources", string.Join(" ", evidence.EnumerateArray()
                .Where(x => x.ValueKind == JsonValueKind.Number).Select(x => $"[{x}]")));
        return string.Join("\n", lines);
    }

    public static string Timings(JsonElement root)
    {
        var lines = new List<string>();
        var timings = Property(root, "timings");
        if (timings.ValueKind == JsonValueKind.Object)
            foreach (var timing in timings.EnumerateObject())
                if (timing.Value.ValueKind == JsonValueKind.Number && timing.Value.TryGetDouble(out var seconds) &&
                    double.IsFinite(seconds) && seconds >= 0)
                    lines.Add($"{timing.Name}: {seconds.ToString("F2", CultureInfo.InvariantCulture)}s");
        return string.Join(" | ", lines);
    }
}
