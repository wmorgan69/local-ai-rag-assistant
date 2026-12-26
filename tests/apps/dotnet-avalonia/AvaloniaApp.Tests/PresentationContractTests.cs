using System.Text.Json;
using System.Xml.Linq;
using AvaloniaApp.ViewModels;

namespace AvaloniaApp.Tests;

public sealed class PresentationContractTests
{
    [Theory]
    [InlineData(true, "Installed")]
    [InlineData(false, "Not installed")]
    public void ModelAvailabilityHasReadableLabel(bool installed, string expected)
    {
        var property = typeof(ModelItem).GetProperty("InstalledLabel");
        Assert.NotNull(property);
        Assert.Equal(expected, property.GetValue(new ModelItem("example", installed, "")));
    }

    [Fact]
    public void FullBuildDoesNotPresentComparisonCountsAsMeasuredChanges()
    {
        var repository = IndexMetadataFixture("""
          ,"refresh_summary":{"mode":"full","unchanged_files":0,"new_or_modified_files":0,
          "removed_or_ineligible_files":0}
          """);
        Assert.Equal("Latest refresh: full build (comparison counts unavailable)", repository.RefreshSummary);
    }

    [Theory]
    [InlineData("\n")]
    [InlineData("\u2028")]
    [InlineData("\u2029")]
    [InlineData("\u202E")]
    [InlineData("\U000E0001")]
    public void AggregatedMetadataLabelsCannotCreateFakeStatusLines(string separator)
    {
        var repository = IndexMetadataFixture(
            ",\"created_at\":\"2026-12-21T20:00:00Z\",\"refresh_summary\":{}", "stale", false)
            with
        { Label = "Repository" + separator + "Other: Ready" };
        var all = RepositoryItem.All([repository]);
        Assert.StartsWith("Repository Other: Ready\nIndexed:", all.IndexTimestamp);
        Assert.StartsWith("Repository Other: Ready\n", all.SkipDetails);
        Assert.Contains("Repository Other: Ready: Stale", all.Availability);
        Assert.StartsWith("Repository Other: Ready\nLatest refresh:", all.RefreshSummary);
    }

    [Fact]
    public void ReadsActualRepositoryAndModelContract()
    {
        using var repositories = JsonDocument.Parse("""
          {"repositories":[{"id":"r","label":"Repository","available":true,
          "index":{"state":"ready","current":true,"generation":"g","skipped_file_count":2}}],"all":false}
          """);
        using var models = JsonDocument.Parse("""
          {"configured":["model:latest","missing"],"installed":["model"],"error":null,"allocations":{}}
          """);
        var parsed = PresentationContract.Repositories(repositories.RootElement);
        var parsedModels = PresentationContract.Models(models.RootElement);
        Assert.Single(parsed);
        Assert.True(parsed[0].Ready);
        Assert.Equal("g", parsed[0].Generation);
        Assert.Equal("2 skipped", parsed[0].SkipBadge);
        Assert.Contains("reported 2 skipped files but provided no details", parsed[0].SkipDetails);
        Assert.DoesNotContain("provided details for 0", parsed[0].SkipDetails);
        Assert.DoesNotContain("2", parsed[0].Availability);
        Assert.True(parsedModels[0].Installed);
        Assert.False(parsedModels[1].Installed);
    }

    [Fact]
    public void UnavailableOrStaleRepositoriesAreNotReady()
    {
        using var doc = JsonDocument.Parse("""
          {"repositories":[
          {"id":"r","label":"stale","available":true,"index":{"state":"stale","current":false}},
          {"id":"s","label":"missing","available":false,"index":{"state":"ready","current":true}}]}
          """);
        Assert.All(PresentationContract.Repositories(doc.RootElement), r => Assert.False(r.Ready));
    }

    [Fact]
    public void IndexMetadataPresentsApiTimestampAndRefreshCounts()
    {
        var repository = IndexMetadataFixture("""
          ,"created_at":"2026-12-21T20:00:00+00:00",
          "refresh_summary":{"mode":"incremental","unchanged_files":12,"new_or_modified_files":3,
          "removed_or_ineligible_files":2,"manifest_reason":"not displayed"}
          """);

        Assert.Equal("Indexed: 2026-12-21T20:00:00+00:00", MetadataText(repository, "IndexTimestamp"));
        Assert.Equal("Latest refresh: 12 unchanged · 3 new or modified · 2 removed or skipped",
            MetadataText(repository, "RefreshSummary"));
        Assert.True(MetadataVisible(repository, "HasIndexTimestamp"));
        Assert.True(MetadataVisible(repository, "HasRefreshSummary"));
    }

    [Theory]
    [InlineData("")]
    [InlineData(""","created_at":null,"refresh_summary":null""")]
    [InlineData(""","created_at":"" """)]
    public void MissingIndexMetadataDoesNotInventTimestampOrCounts(string metadata)
    {
        var repository = IndexMetadataFixture(metadata);
        Assert.Equal("", MetadataText(repository, "IndexTimestamp"));
        Assert.Equal("", MetadataText(repository, "RefreshSummary"));
        Assert.False(MetadataVisible(repository, "HasIndexTimestamp"));
        Assert.False(MetadataVisible(repository, "HasRefreshSummary"));
        Assert.True(repository.Ready);
        Assert.Equal("Ready", repository.ReadinessLabel);
    }

    [Theory]
    [InlineData(""","created_at":42,"refresh_summary":[]""")]
    [InlineData(""","created_at":"not a timestamp","refresh_summary":"bad" """)]
    [InlineData(""","created_at":{},"refresh_summary":true""")]
    [InlineData(""","created_at":"2026-02-30T20:00:00Z","refresh_summary":false""")]
    [InlineData(""","created_at":"2026-12-21T20:00:00Z\nspoofed","refresh_summary":0""")]
    public void InvalidOptionalIndexMetadataPreservesExistingStateAndSkipWarnings(string metadata)
    {
        var repository = IndexMetadataFixture(metadata, "stale", false);
        Assert.Contains("unavailable", MetadataText(repository, "IndexTimestamp"));
        Assert.Contains("unavailable", MetadataText(repository, "RefreshSummary"));
        Assert.False(repository.Ready);
        Assert.Equal("Stale", repository.ReadinessLabel);
        Assert.Equal("Index: stale", repository.Availability);
        Assert.Contains("example.cs: too large", repository.SkipDetails);
    }

    [Theory]
    [InlineData("""{"unchanged_files":7}""", "7 unchanged · unknown new or modified · unknown removed or skipped")]
    [InlineData("""{"unchanged_files":-1,"new_or_modified_files":"2","removed_or_ineligible_files":0}""",
        "unknown unchanged · unknown new or modified · 0 removed or skipped")]
    [InlineData("""{"unchanged_files":1.5,"new_or_modified_files":null,"removed_or_ineligible_files":99999999999999999999999}""",
        "unknown unchanged · unknown new or modified · unknown removed or skipped")]
    [InlineData("""{"extra":"do not display"}""", "unknown unchanged · unknown new or modified · unknown removed or skipped")]
    public void PartialRefreshMetadataDoesNotDefaultUnknownCountsToZero(string summary, string expected)
    {
        var repository = IndexMetadataFixture(",\"refresh_summary\":" + summary);
        Assert.Equal("Latest refresh: " + expected, MetadataText(repository, "RefreshSummary"));
        Assert.True(repository.Ready);
    }

    [Fact]
    public void AllRepositoriesLabelIndexMetadataWithoutConcealingAttentionStates()
    {
        var ready = IndexMetadataFixture("""
          ,"created_at":"2026-12-21T20:00:00Z","refresh_summary":{"unchanged_files":1,
          "new_or_modified_files":0,"removed_or_ineligible_files":0}
          """) with { Id = "ready", Label = "Ready repository" };
        var unavailable = IndexMetadataFixture(""","created_at":false,"refresh_summary":[]""",
            "unavailable", false) with
        { Id = "unavailable", Label = "Unavailable repository", Available = false };
        var missing = IndexMetadataFixture("") with { Id = "missing", Label = "No metadata" };

        var all = RepositoryItem.All([ready, unavailable, missing]);
        Assert.Equal("Ready repository\nIndexed: 2026-12-21T20:00:00Z\n\nUnavailable repository\n" +
            MetadataText(unavailable, "IndexTimestamp"), MetadataText(all, "IndexTimestamp"));
        Assert.Equal("Ready repository\n" + MetadataText(ready, "RefreshSummary") +
            "\n\nUnavailable repository\n" + MetadataText(unavailable, "RefreshSummary"),
            MetadataText(all, "RefreshSummary"));
        Assert.Equal("Some unavailable", all.ReadinessLabel);
        Assert.False(all.Ready);
        Assert.Contains("Unavailable repository: Unavailable", all.Availability);
        Assert.Contains("example.cs: too large", all.SkipDetails);
        var withoutMetadata = RepositoryItem.All([missing]);
        Assert.False(MetadataVisible(withoutMetadata, "HasIndexTimestamp"));
        Assert.False(MetadataVisible(withoutMetadata, "HasRefreshSummary"));
    }

    [Fact]
    public void IndexMetadataOutputIsBoundedAndDoesNotEchoArbitraryPayloads()
    {
        var large = new string('x', 10000);
        var repository = IndexMetadataFixture(",\"created_at\":" + JsonSerializer.Serialize(large) +
            ",\"refresh_summary\":{\"unchanged_files\":9223372036854775807,\"extra\":" +
            JsonSerializer.Serialize(large) + "}");
        Assert.Contains("unavailable", MetadataText(repository, "IndexTimestamp"));
        Assert.Contains("9223372036854775807 unchanged", MetadataText(repository, "RefreshSummary"));
        Assert.True(MetadataText(repository, "IndexTimestamp").Length < 256);
        Assert.True(MetadataText(repository, "RefreshSummary").Length < 256);
        Assert.DoesNotContain("xxxx", MetadataText(repository, "RefreshSummary"));
    }

    private static RepositoryItem IndexMetadataFixture(string metadata, string state = "ready", bool current = true)
    {
        using var document = JsonDocument.Parse(
            "{\"repositories\":[{\"id\":\"r\",\"label\":\"Repository\",\"available\":true,\"index\":{" +
            "\"state\":" + JsonSerializer.Serialize(state) + ",\"current\":" +
            JsonSerializer.Serialize(current) + ",\"skipped_file_count\":1," +
            "\"skipped_files\":[\"example.cs: too large\"]" + metadata + "}}]}");
        return Assert.Single(PresentationContract.Repositories(document.RootElement));
    }

    private static string MetadataText(RepositoryItem repository, string name)
    {
        var property = typeof(RepositoryItem).GetProperty(name);
        Assert.NotNull(property);
        return Assert.IsType<string>(property.GetValue(repository));
    }

    private static bool MetadataVisible(RepositoryItem repository, string name)
    {
        var property = typeof(RepositoryItem).GetProperty(name);
        Assert.NotNull(property);
        return Assert.IsType<bool>(property.GetValue(repository));
    }

    [Fact]
    public void ReadsSourceProvenanceWarningsAndIterativeDetailsAsPlainText()
    {
        using var doc = JsonDocument.Parse("""
          {"answer":"<script>untrusted</script>","attribution":{"question":"q","model":"m","method":"Iterative","repository_scope":"repo"},
           "sources":[{"repository":"repo","path":"docs/a.md","start_line":3,"end_line":9,"excerpt":"![x](https://bad)"}],
           "warnings":["stale"],"evidence_numbers":[1],"incomplete_source_numbers":[1],
           "details":{"required":["x"]},"timings":{"total":0.5}}
          """);
        var result = PresentationContract.Answer(doc.RootElement);
        Assert.Equal("<script>untrusted</script>", result.Text);
        Assert.Contains("repo", result.Sources[0].Header);
        Assert.Contains("docs/a.md", result.Sources[0].Header);
        Assert.Contains("3", result.Sources[0].Header);
        Assert.Contains("9", result.Sources[0].Header);
        Assert.Contains("![x]", result.Sources[0].Excerpt);
        Assert.Contains("stale", result.Warning);
        Assert.Contains("Search targets (model interpretation): x", result.Details);
        Assert.Contains("total: 0.50s", AnswerFormatting.Timings(doc.RootElement));
    }

    [Theory]
    [InlineData("No citations", false)]
    [InlineData("Out of range [3]", false)]
    [InlineData("Zero [0]", false)]
    [InlineData("Huge [9999999999999999999999999]", false)]
    [InlineData("First [1]", true)]
    [InlineData("Second [2]", true)]
    [InlineData("Mixed [99] and [2]", true)]
    public void CitationMustReferToAnExistingSource(string answer, bool hasValidCitation)
    {
        var result = AnswerFixture(answer, "[1,2]");
        Assert.Equal(!hasValidCitation, result.Warning.Contains("No citations matching", StringComparison.Ordinal));
        Assert.Contains("API warning", result.Warning);
    }

    [Fact]
    public void CitationWithoutAnySourcesDoesNotSuppressWarning()
    {
        var result = AnswerFixture("Claim [1]", "[]");
        Assert.Contains("No citations matching", result.Warning);
    }

    [Fact]
    public void IncompleteNumbersFlagOnlyMatchingSourceHeadersAndPreserveExcerpts()
    {
        var result = AnswerFixture("Answer [1]", "[1,2]", "[2,2,99]");

        Assert.DoesNotContain("excerpt may contain incomplete lines", result.Sources[0].Header, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("excerpt may contain incomplete lines", result.Sources[1].Header, StringComparison.OrdinalIgnoreCase);
        Assert.Contains("[2]", result.Sources[1].Header);
        Assert.Contains("repo / b.cs", result.Sources[1].Header);
        Assert.Equal("original <text> A", result.Sources[0].Excerpt);
        Assert.Equal("original <text> B", result.Sources[1].Excerpt);
        Assert.Contains("completeness information", result.Warning);
    }

    [Fact]
    public void MalformedIncompleteSourceNumberShowsWarningAndRetainsValidFlags()
    {
        var result = AnswerFixture("Answer [1]", "[1,2]", """["1",2]""");
        Assert.Contains("completeness information", result.Warning);
        Assert.Contains("excerpt may contain incomplete lines", result.Sources[1].Header);
        Assert.Equal("original <text> A", result.Sources[0].Excerpt);
        Assert.Contains("completeness information", result.Warning);
    }

    [Theory]
    [InlineData("null")]
    [InlineData("{}")]
    [InlineData("[0]")]
    public void InvalidCompletenessMetadataShowsWarningWithoutLosingAnswer(string incomplete)
    {
        var result = AnswerFixture("Answer [1]", "[1]", incomplete);
        Assert.Equal("Answer [1]", result.Text);
        Assert.Contains("completeness information", result.Warning);
        Assert.Equal("original <text> A", result.Sources[0].Excerpt);
    }

    [Fact]
    public void MissingCompletenessMetadataWarnsAndPreservesAnswer()
    {
        using var doc = JsonDocument.Parse("""
          {"answer":"Answer [1]","attribution":{"question":"q","model":"m","method":"Semantic","repository_scope":"repo"},
           "sources":[{"repository":"repo","path":"a.cs","start_line":1,"end_line":2,"excerpt":"source text"}],
           "warnings":[],"evidence_numbers":[],"details":{},"timings":{}}
          """);
        var result = PresentationContract.Answer(doc.RootElement);
        Assert.Equal("Answer [1]", result.Text);
        Assert.Contains("completeness information", result.Warning);
        Assert.Contains("completeness information", result.Warning);
        Assert.Equal("source text", result.Sources[0].Excerpt);
    }

    [Fact]
    public void CollapsedSourceHeaderDisplaysPresentationFlag()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        var sources = Assert.Single(document.Descendants(ui + "ItemsControl"),
            e => (string?)e.Attribute("ItemsSource") == "{Binding Sources}");
        Assert.Contains(sources.Descendants(ui + "TextBlock"),
            e => (string?)e.Attribute("Text") == "{Binding Header}");
    }

    [Fact]
    public void AnswerDetailsAreReadableRatherThanRawJson()
    {
        using var doc = JsonDocument.Parse("""
          {"answer":"Answer [1]","attribution":{"question":"q","model":"m","method":"Iterative","repository_scope":"repo"},
           "sources":[{"repository":"repo","path":"a","start_line":1,"end_line":2,"excerpt":"source"}],
           "warnings":[],"evidence_numbers":[1],"incomplete_source_numbers":[],
           "details":{"model_calls":2,"stage":"Done","objective":"Find UI","required":["framework"],"distinctions":[],"rounds":[[1,["ui"]]],"gaps":[],"candidate_assessments":[]},
           "timings":{"Repository check":0.1,"Retrieval":1.25,"Total":2.5}}
          """);
        var result = PresentationContract.Answer(doc.RootElement);
        Assert.Contains("Find UI", result.Details);
        Assert.Contains("framework", result.Details);
        Assert.Contains("Retrieval: 1.25s", AnswerFormatting.Timings(doc.RootElement));
        Assert.DoesNotContain("Retrieval: 1.25s", result.Details);
        Assert.DoesNotContain("\"model_calls\"", result.Details);
    }

    [Fact]
    public void MixedValidAndInvalidCitationsWarnAboutInvalidReferences()
    {
        var result = AnswerFixture("Claim [99]; another claim [1]", "[1,2]");
        Assert.Contains("out of range", result.Warning);
        Assert.DoesNotContain("No citations matching", result.Warning);
    }

    [Theory]
    [InlineData("Example code `items[1]`")]
    [InlineData("Example code ``items[1]``")]
    [InlineData("Example:\n```text\nitems[1]\n```")]
    [InlineData("Example:\n~~~text\nitems[1]\n~~~")]
    [InlineData("Example:\n    items[1]")]
    public void CitationMarkersInCodeDoNotSuppressUncitedWarning(string answer)
    {
        var result = AnswerFixture(answer, "[1]");
        Assert.Contains("No citations matching", result.Warning);
    }

    [Fact]
    public void PartialIterativeProgressRetainsAvailableStage()
    {
        var job = new AvaloniaApp.Api.JobResponse("j", "answer", "running",
            new() { ["phase"] = "Retrieval", ["details"] = JsonSerializer.SerializeToElement(new { stage = "Planning", model_calls = 1 }) },
            null, null, null);
        var progress = AnswerFormatting.Progress(job, "Iterative");
        Assert.Contains("Planning", progress);
        Assert.Contains("Model calls: 1", progress);
        Assert.DoesNotContain("Literal searches: 0", progress);
    }

    [Fact]
    public void AgentProgressShowsBoundedDecisionAndToolCounts()
    {
        var job = new AvaloniaApp.Api.JobResponse("j", "answer", "running",
            new()
            {
                ["phase"] = "Retrieval",
                ["details"] = JsonSerializer.SerializeToElement(new
                {
                    model_calls = 2,
                    tool_steps = 3,
                    activity = Array.Empty<object>(),
                }),
            },
            null, null, null);

        var progress = AnswerFormatting.Progress(job, "Agent");

        Assert.Contains("Agent · Model decisions: 2 of 5 · Tool steps: 3 of 4", progress);
    }

    [Fact]
    public void AgentActivityIsReadableAndIncludesRequestResultAndStopReason()
    {
        using var doc = JsonDocument.Parse("""
          {"details":{"stop_reason":"answered","model_calls":3,"tool_steps":2,"activity":[
            {"sequence":1,"action":"Inspect","status":"complete","request":{"source_id":"S1"},
             "result":{"source_id":"S1","path":"src/widget.cs","excerpt":"private repository text"}},
            {"sequence":2,"action":"Finish","status":"answered","request":{"evidence":["S1"]},
             "result":{"source_ids":["S1"]}}
          ]}}
          """);

        var activity = AnswerFormatting.AgentActivity(doc.RootElement);

        Assert.Contains("Stop reason: answered", activity);
        Assert.Contains("Model decisions: 3 of 5", activity);
        Assert.Contains("Tool steps: 2 of 4", activity);
        Assert.Contains("1. Inspect — complete", activity);
        Assert.Contains("\"path\": \"src/widget.cs\"", activity);
        Assert.Contains("[source excerpt omitted from activity trace]", activity);
        Assert.DoesNotContain("private repository text", activity);
        Assert.Contains("2. Finish — answered", activity);
        Assert.DoesNotContain("\"activity\"", activity);
    }

    [Fact]
    public void MissingAgentProgressCountsRemainUnknown()
    {
        var job = new AvaloniaApp.Api.JobResponse("j", "answer", "running",
            new() { ["details"] = JsonSerializer.SerializeToElement(new { activity = Array.Empty<object>() }) },
            null, null, null);

        var progress = AnswerFormatting.Progress(job, "Agent");

        Assert.Contains("Model decisions: unknown of 5", progress);
        Assert.Contains("Tool steps: unknown of 4", progress);
    }

    [Fact]
    public void LongAgentActivityFieldsAreBoundedWithAnExplicitMarker()
    {
        var privateValue = new string('x', 5_000);
        var json = JsonSerializer.Serialize(new
        {
            details = new
            {
                activity = new[]
                {
                    new
                    {
                        sequence = 1,
                        action = "Search",
                        status = "complete",
                        request = new { query = privateValue },
                        result = new { sources = Array.Empty<string>() },
                    },
                },
            },
        });
        using var doc = JsonDocument.Parse(json);

        var activity = AnswerFormatting.AgentActivity(doc.RootElement);

        Assert.Contains("[activity field truncated after 4,096 characters]", activity);
        Assert.DoesNotContain(privateValue, activity);
    }

    [Fact]
    public void AgentActivityBoundsMetadataAndEventCount()
    {
        var oversizedMetadata = new string('m', 300);
        var json = JsonSerializer.Serialize(new
        {
            details = new
            {
                stop_reason = oversizedMetadata,
                activity = Enumerable.Range(1, 40).Select(sequence => new
                {
                    sequence,
                    action = oversizedMetadata,
                    status = oversizedMetadata,
                }),
            },
        });
        using var doc = JsonDocument.Parse(json);

        var activity = AnswerFormatting.AgentActivity(doc.RootElement);

        Assert.Contains("[metadata truncated after 256 characters]", activity);
        Assert.DoesNotContain(oversizedMetadata, activity);
        Assert.Contains("[additional activity events omitted after 32]", activity);
        Assert.DoesNotContain("40.", activity);
    }

    [Fact]
    public void InvalidAgentActivitySequenceDoesNotExpandTheTrace()
    {
        var oversizedSequence = new string('9', 5_000);
        var json = "{\"details\":{\"activity\":[{\"sequence\":" + oversizedSequence +
            ",\"action\":\"Search\",\"status\":\"complete\"}]}}";
        using var doc = JsonDocument.Parse(json);

        var activity = AnswerFormatting.AgentActivity(doc.RootElement);

        Assert.Contains("?. Search — complete", activity);
        Assert.DoesNotContain(oversizedSequence, activity);
    }

    [Fact]
    public void MainAnswerAreaIncludesProgressAndCollapsibleSearchDetails()
    {
        var document = XDocument.Load(Path.Combine(AppContext.BaseDirectory, "MainWindow.axaml"));
        XNamespace ui = "https://github.com/avaloniaui";
        var main = Assert.Single(document.Descendants(ui + "Border"),
            e => (string?)e.Attribute(XName.Get("Name", "http://schemas.microsoft.com/winfx/2006/xaml")) == "MainPanel");
        Assert.Contains(main.Descendants(), e => (string?)e.Attribute("Text") == "{Binding AnswerProgress}");
        Assert.Contains(main.Descendants(ui + "Expander"), e => (string?)e.Attribute("Header") == "Search details");
        Assert.Contains(main.Descendants(ui + "Expander"),
            e => (string?)e.Attribute("Header") == "Agent activity" &&
                 (string?)e.Attribute("IsVisible") == "{Binding HasAgentActivity}");
        Assert.Contains(document.Descendants(ui + "TextBlock"),
            e => (string?)e.Attribute("Text") ==
                 "Experimental read-only harness: up to 5 model decisions and 4 tool steps." &&
                 (string?)e.Attribute("IsVisible") == "{Binding IsAgentSelected}");
        Assert.Contains(main.Descendants(), e => e.Name.LocalName == "SafeAnswerText" &&
            (string?)e.Attribute("Markdown") == "{Binding AnswerText}");
    }

    [Fact]
    public void AnswerFormattingProducesSelectableStyledTextWithoutActiveContent()
    {
        var type = typeof(PresentationContract).Assembly.GetType("AvaloniaApp.Views.SafeAnswerText");
        Assert.NotNull(type);
        var control = Assert.IsAssignableFrom<Avalonia.Controls.SelectableTextBlock>(Activator.CreateInstance(type));
        type.GetProperty("Markdown")!.SetValue(control,
            "**React** and `TypeScript` [1] <script>bad</script> ![x](https://example.invalid)");
        Assert.Contains(control.Inlines!, inline => inline is Avalonia.Controls.Documents.Run run &&
            run.Text == "React" && run.FontWeight == Avalonia.Media.FontWeight.Bold);
        Assert.DoesNotContain(control.Inlines!, inline => inline is Avalonia.Controls.Documents.InlineUIContainer);
        Assert.Contains("<script>", string.Concat(control.Inlines!.OfType<Avalonia.Controls.Documents.Run>().Select(r => r.Text)));
    }

    private static AnswerPresentation AnswerFixture(string answer, string sourceIds, string incomplete = "[]")
    {
        using var sourceNumbers = JsonDocument.Parse(sourceIds);
        var sources = sourceNumbers.RootElement.EnumerateArray().Select(number => new
        {
            repository = "repo",
            path = number.GetInt32() == 1 ? "a.cs" : "b.cs",
            start_line = 1,
            end_line = 2,
            excerpt = number.GetInt32() == 1 ? "original <text> A" : "original <text> B",
        });
        using var incompleteNumbers = JsonDocument.Parse(incomplete);
        var root = JsonSerializer.SerializeToElement(new
        {
            answer,
            attribution = new { question = "q", model = "m", method = "Iterative", repository_scope = "repo" },
            sources,
            warnings = new[] { "API warning" },
            evidence_numbers = Array.Empty<int>(),
            incomplete_source_numbers = incompleteNumbers.RootElement,
            details = new { },
            timings = new { },
        });
        return PresentationContract.Answer(root);
    }
}
