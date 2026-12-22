using System.Text.Json;
using System.Text.RegularExpressions;
using System.Text;
using System.Globalization;

namespace AvaloniaApp.ViewModels;

public sealed record RepositoryItem(
    string Id, string Label, string Availability, bool Ready, string? Generation, bool Available,
    string State = "unknown", int SkippedFileCount = 0, string SkipDetails = "",
    bool SkippedFilesTruncated = false, string IndexTimestamp = "", string RefreshSummary = "")
{
    public static RepositoryItem All(IReadOnlyList<RepositoryItem> repositories) =>
        new("all", "All repositories",
            repositories.All(r => r.Ready) ? "All repositories are ready." :
                "Repositories requiring attention:\n" + string.Join("\n",
                    repositories.Where(r => !r.Ready).Select(r => $"{MetadataLabel(r.Label)}: {r.ReadinessLabel}")),
            repositories.All(r => r.Ready), null, repositories.All(r => r.Available),
            SkippedFileCount: repositories.Sum(r => r.SkippedFileCount),
            SkipDetails: string.Join("\n\n", repositories.Where(r => r.HasSkippedFiles)
                .Select(r => $"{MetadataLabel(r.Label)}\n{r.SkipDetails}")),
            SkippedFilesTruncated: repositories.Any(r => r.SkippedFilesTruncated),
            IndexTimestamp: string.Join("\n\n", repositories.Where(r => r.HasIndexTimestamp)
                .Select(r => $"{MetadataLabel(r.Label)}\n{r.IndexTimestamp}")),
            RefreshSummary: string.Join("\n\n", repositories.Where(r => r.HasRefreshSummary)
                .Select(r => $"{MetadataLabel(r.Label)}\n{r.RefreshSummary}")));

    private static string MetadataLabel(string label) =>
        string.Concat(label.EnumerateRunes().Select(c => Rune.GetUnicodeCategory(c) is UnicodeCategory.Control or
            UnicodeCategory.Format or UnicodeCategory.LineSeparator or UnicodeCategory.ParagraphSeparator
            ? " " : c.ToString()));

    public bool HasIndexTimestamp => !string.IsNullOrWhiteSpace(IndexTimestamp);
    public bool HasRefreshSummary => !string.IsNullOrWhiteSpace(RefreshSummary);

    public string ReadinessLabel => Id == "all"
        ? !Available ? "Some unavailable" : Ready ? "All ready" : "Multiple scopes"
        : !Available || State == "unavailable" ? "Unavailable"
        : State switch
        {
            "ready" => Ready ? "Ready" : "Stale",
            "stale" => "Stale",
            "missing" => "Not indexed",
            "indexing" => "Indexing",
            "incompatible" => "Incompatible",
            _ => "Index status unknown",
        };

    public string SkipBadge => SkippedFileCount > 0
        ? $"{SkippedFileCount} skipped"
        : HasSkippedFiles ? "Warnings" : "";

    public bool HasSkippedFiles => SkippedFileCount > 0 ||
        !string.IsNullOrWhiteSpace(SkipDetails) || SkippedFilesTruncated;
}

public sealed record ModelItem(string Name, bool Installed, string Allocation)
{
    public string InstalledLabel => Installed ? "Installed" : "Not installed";
}
public sealed record SourceItem(
    string Header, string Excerpt, IReadOnlyList<MermaidDiagramViewModel> MermaidDiagrams);
public sealed record AnswerPresentation(
    string Text, string Context, string Warning, string Details, IReadOnlyList<SourceItem> Sources);

public static class PresentationContract
{
    public static IReadOnlyList<RepositoryItem> Repositories(JsonElement root)
    {
        var result = new List<RepositoryItem>();
        foreach (var repo in root.GetProperty("repositories").EnumerateArray())
        {
            var index = repo.GetProperty("index");
            var state = index.GetProperty("state").GetString() ?? "unknown";
            var available = repo.GetProperty("available").GetBoolean();
            var current = index.TryGetProperty("current", out var value) && value.GetBoolean();
            var generation = index.TryGetProperty("generation", out var gen) &&
                gen.ValueKind == JsonValueKind.String ? gen.GetString() : null;
            var status = available ? $"Index: {state}" : "Repository unavailable";
            var skippedFileCount = 0;
            if (index.TryGetProperty("skipped_file_count", out var count))
            {
                if (count.ValueKind != JsonValueKind.Number ||
                    !count.TryGetInt32(out skippedFileCount) || skippedFileCount < 0)
                    throw new JsonException("Invalid skipped file count.");
            }

            var skippedFiles = new List<string>();
            if (index.TryGetProperty("skipped_files", out var skipped))
            {
                if (skipped.ValueKind != JsonValueKind.Array)
                    throw new JsonException("Invalid skipped file details.");
                foreach (var item in skipped.EnumerateArray())
                    skippedFiles.Add(item.GetString() ?? throw new JsonException());
            }

            var skippedFilesTruncated = false;
            if (index.TryGetProperty("skipped_files_truncated", out var truncated))
            {
                if (truncated.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
                    throw new JsonException("Invalid skipped file truncation flag.");
                skippedFilesTruncated = truncated.GetBoolean();
            }

            var skipDetails = new List<string>();
            if (skippedFileCount > 0 && skippedFiles.Count == 0)
                skipDetails.Add($"The API reported {skippedFileCount} skipped files but provided no details.");
            else
                skipDetails.AddRange(skippedFiles);
            if (skippedFiles.Count > 0 &&
                skippedFileCount > skippedFiles.Count && !skippedFilesTruncated)
                skipDetails.Add(
                    $"The API provided details for {skippedFiles.Count} of {skippedFileCount} skipped files.");
            if (skippedFilesTruncated)
                skipDetails.Add("Skipped-file details were truncated by the API.");

            result.Add(new RepositoryItem(
                repo.GetProperty("id").GetString() ?? throw new JsonException(),
                repo.GetProperty("label").GetString() ?? throw new JsonException(),
                status, available && current && state == "ready", generation, available, state,
                skippedFileCount, string.Join("\n", skipDetails), skippedFilesTruncated,
                IndexTimestamp(index), RefreshSummary(index)));
        }
        return result;
    }

    private static string IndexTimestamp(JsonElement index)
    {
        if (!index.TryGetProperty("created_at", out var createdAt) ||
            createdAt.ValueKind == JsonValueKind.Null)
            return "";
        if (createdAt.ValueKind == JsonValueKind.String)
        {
            var timestamp = createdAt.GetString()!;
            if (timestamp.Length == 0)
                return "";
            if (timestamp.Length <= 128 &&
                Regex.IsMatch(timestamp,
                    @"\A[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-][0-9]{2}:[0-9]{2})\z",
                    RegexOptions.CultureInvariant) &&
                DateTimeOffset.TryParse(timestamp, CultureInfo.InvariantCulture, DateTimeStyles.None, out _))
                return $"Indexed: {timestamp}";
        }
        return "Indexed timestamp unavailable (invalid metadata).";
    }

    private static string RefreshSummary(JsonElement index)
    {
        if (!index.TryGetProperty("refresh_summary", out var summary) ||
            summary.ValueKind == JsonValueKind.Null)
            return "";
        if (summary.ValueKind != JsonValueKind.Object)
            return "Latest refresh unavailable (invalid metadata).";
        if (summary.TryGetProperty("mode", out var mode) &&
            mode.ValueKind == JsonValueKind.String && mode.GetString() == "full")
            return "Latest refresh: full build (comparison counts unavailable)";

        static string Count(JsonElement summary, string name) =>
            summary.TryGetProperty(name, out var field) && field.ValueKind == JsonValueKind.Number &&
            field.TryGetInt64(out var count) && count >= 0
                ? count.ToString(CultureInfo.InvariantCulture) : "unknown";

        return $"Latest refresh: {Count(summary, "unchanged_files")} unchanged · " +
            $"{Count(summary, "new_or_modified_files")} new or modified · " +
            $"{Count(summary, "removed_or_ineligible_files")} removed or skipped";
    }

    public static IReadOnlyList<ModelItem> Models(JsonElement root)
    {
        static string Normalized(string value) =>
            value.EndsWith(":latest", StringComparison.Ordinal) ? value[..^7] : value;
        var installed = root.GetProperty("installed").EnumerateArray()
            .Select(x => Normalized(x.GetString() ?? throw new JsonException()))
            .ToHashSet(StringComparer.Ordinal);
        var result = new List<ModelItem>();
        foreach (var item in root.GetProperty("configured").EnumerateArray())
        {
            var name = item.GetString() ?? throw new JsonException();
            var allocation = "Unknown";
            if (root.TryGetProperty("allocations", out var allocations) &&
                allocations.TryGetProperty(name, out var entry) &&
                entry.TryGetProperty("allocation", out var observed))
                allocation = observed.GetString() ?? "Unknown";
            result.Add(new ModelItem(name, installed.Contains(Normalized(name)), allocation));
        }
        return result;
    }

    public static AnswerPresentation Answer(JsonElement root) => Answer(root, null);

    internal static AnswerPresentation Answer(JsonElement root, IMermaidPreviewRenderer? renderer)
    {
        var answer = root.GetProperty("answer").GetString() ?? throw new JsonException();
        var attribution = root.GetProperty("attribution");
        var context = $"Question: {attribution.GetProperty("question")}\n" +
            $"Model: {attribution.GetProperty("model")}\n" +
            $"Method: {attribution.GetProperty("method")}\n" +
            $"Scope: {attribution.GetProperty("repository_scope")}";
        var warnings = root.GetProperty("warnings").EnumerateArray()
            .Select(x => x.GetString() ?? "").ToList();
        var sourceElements = root.GetProperty("sources");
        var sourceCount = sourceElements.GetArrayLength();
        var incomplete = new HashSet<int>();
        var hasIncompleteMetadata = root.TryGetProperty("incomplete_source_numbers", out var incompleteElement);
        var invalidIncompleteMetadata = !hasIncompleteMetadata || incompleteElement.ValueKind != JsonValueKind.Array;
        if (!invalidIncompleteMetadata)
        {
            foreach (var number in incompleteElement.EnumerateArray())
            {
                if (number.ValueKind != JsonValueKind.Number || !number.TryGetInt32(out var value) ||
                    value < 1 || value > sourceCount)
                    invalidIncompleteMetadata = true;
                else
                    incomplete.Add(value);
            }
        }
        if (invalidIncompleteMetadata)
            warnings.Add("Source completeness information was invalid or unavailable; inspect all source excerpts.");
        var sources = new List<SourceItem>();
        var remainingDiagrams = 3;
        var n = 0;
        foreach (var source in sourceElements.EnumerateArray())
        {
            n++;
            var header = $"[{n}] {source.GetProperty("repository")} / {source.GetProperty("path")} " +
                $"lines {source.GetProperty("start_line")}–{source.GetProperty("end_line")}";
            if (incomplete.Contains(n))
                header += " — excerpt may contain incomplete lines";
            var excerpt = source.GetProperty("excerpt").GetString() ?? "";
            var detectedDiagrams = MermaidFenceExtractor.Extract(excerpt, remainingDiagrams + 1);
            var diagrams = detectedDiagrams.Take(remainingDiagrams)
                .Select(diagram => new MermaidDiagramViewModel(diagram, renderer)).ToArray();
            remainingDiagrams -= diagrams.Length;
            if (detectedDiagrams.Count > 0)
            {
                header += " · Mermaid diagram";
                if (detectedDiagrams.Count > diagrams.Length)
                    header += " (preview limit reached)";
            }
            sources.Add(new SourceItem(header, excerpt, diagrams));
        }
        var citations = Regex.Matches(WithoutCode(answer), @"\[([0-9]+)\]", RegexOptions.CultureInvariant);
        var hasSourceCitation = citations.Any(match => int.TryParse(match.Groups[1].Value, out var number) &&
            number >= 1 && number <= sources.Count);
        if (!hasSourceCitation)
            warnings.Add("No citations matching the listed sources were found.");
        if (citations.Any(match => !int.TryParse(match.Groups[1].Value, out var number) ||
            number < 1 || number > sources.Count))
            warnings.Add("Some citation numbers are out of range; inspect the listed sources.");
        var details = AnswerFormatting.Details(root);
        return new AnswerPresentation(answer, context, string.Join("\n", warnings), details, sources);
    }

    // This is a conservative presence heuristic, not a Markdown parser or evidence check.
    private static string WithoutCode(string answer)
    {
        var output = new StringBuilder(answer.Length);
        char fence = '\0';
        var fenceLength = 0;
        foreach (var line in answer.Replace("\r\n", "\n", StringComparison.Ordinal).Split('\n'))
        {
            var trimmed = line.TrimStart(' ');
            var indentation = line.Length - trimmed.Length;
            var marker = trimmed.Length > 0 ? trimmed[0] : '\0';
            var length = 0;
            if (marker is '`' or '~')
                while (length < trimmed.Length && trimmed[length] == marker) length++;
            if (indentation <= 3 && length >= 3)
            {
                if (fence == '\0') { fence = marker; fenceLength = length; }
                else if (fence == marker && length >= fenceLength &&
                    string.IsNullOrWhiteSpace(trimmed[length..])) fence = '\0';
                output.Append('\n');
                continue;
            }
            if (fence != '\0' || indentation >= 4) { output.Append('\n'); continue; }
            for (var index = 0; index < line.Length;)
            {
                if (line[index] == '`')
                {
                    var runEnd = index;
                    while (runEnd < line.Length && line[runEnd] == '`') runEnd++;
                    var runLength = runEnd - index;
                    var search = runEnd;
                    var matched = false;
                    while (search < line.Length)
                    {
                        var end = line.IndexOf('`', search);
                        if (end < 0) break;
                        var closeEnd = end;
                        while (closeEnd < line.Length && line[closeEnd] == '`') closeEnd++;
                        if (closeEnd - end == runLength)
                        {
                            index = closeEnd;
                            matched = true;
                            break;
                        }
                        search = closeEnd;
                    }
                    if (matched) continue;
                    output.Append(line.AsSpan(index, runLength));
                    index = runEnd;
                    continue;
                }
                output.Append(line[index++]);
            }
            output.Append('\n');
        }
        return output.ToString();
    }
}
