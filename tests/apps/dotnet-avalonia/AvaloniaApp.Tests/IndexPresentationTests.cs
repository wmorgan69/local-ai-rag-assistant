using AvaloniaApp.ViewModels;

namespace AvaloniaApp.Tests;

public sealed class IndexPresentationTests
{
    private static readonly RepositoryItem Missing =
        new("a", "Repository A", "Index: missing", false, null, true, "missing");
    private static readonly RepositoryItem OtherMissing =
        new("b", "Repository B", "Index: missing", false, null, true, "missing");
    private static readonly RepositoryItem Ready =
        new("b", "Repository B", "Index: ready", true, "g", true, "ready");

    [Fact]
    public void OwnedFirstBuildShowsTargetProgressAndCancellation()
    {
        var owned = new IndexOperation("a", "Repository A", "running", "Embedding", 4, 10, true);
        var state = IndexPresentation.Create(Missing, owned, false, false);

        Assert.True(state.ShowMainStatus);
        Assert.Equal("Building index", state.MainTitle);
        Assert.Contains("Repository A", state.SidebarMessage);
        Assert.Contains("this session", state.SidebarMessage);
        Assert.Contains("Embedding", state.MainMessage);
        Assert.Contains("4 / 10", state.MainMessage);
        Assert.True(state.ShowCancel);
    }

    [Fact]
    public void GlobalBuildDoesNotClaimItsTargetOrOfferCancellation()
    {
        var state = IndexPresentation.Create(Missing, null, true, false);

        Assert.True(state.ShowMainStatus);
        Assert.Equal("Waiting to build index", state.MainTitle);
        Assert.Contains("Repository A", state.MainMessage);
        Assert.Contains("does not identify", state.MainMessage);
        Assert.False(state.ShowCancel);
        Assert.DoesNotContain("this session", state.SidebarMessage);
    }

    [Fact]
    public void OwnedJobRemainsVisibleAfterChangingScopeWithoutMislabelingTarget()
    {
        var owned = new IndexOperation("a", "Repository A", "running", "Scanning", 1, 2, true);
        var state = IndexPresentation.Create(OtherMissing, owned, false, false);

        Assert.True(state.ShowMainStatus);
        Assert.Equal("Waiting to build index", state.MainTitle);
        Assert.Contains("Repository A", state.MainMessage);
        Assert.Contains("Repository B", state.MainMessage);
        Assert.Contains("Repository A", state.SidebarMessage);
        Assert.True(state.ShowCancel);
    }

    [Fact]
    public void ReadyScopeKeepsQuestionVisibleWhileGlobalActivityBlocksActions()
    {
        var state = IndexPresentation.Create(Ready, null, true, false);

        Assert.False(state.ShowMainStatus);
        Assert.True(state.ShowSidebarStatus);
        Assert.False(state.ShowCancel);
    }

    [Theory]
    [InlineData("failure")]
    [InlineData("cancelled")]
    [InlineData("unknown")]
    public void FailedCancelledOrUnknownFirstBuildDoesNotLookSuccessful(string jobState)
    {
        var owned = new IndexOperation("a", "Repository A", jobState, "", null, null, false);
        var state = IndexPresentation.Create(Missing, owned, false, jobState == "unknown");

        Assert.True(state.ShowMainStatus);
        Assert.False(state.ShowCancel);
        Assert.DoesNotContain("complete", state.MainMessage, StringComparison.OrdinalIgnoreCase);
    }

    [Fact]
    public void SubmittingOrCancellationRequestedDoesNotOfferRepeatedCancel()
    {
        var submitting = new IndexOperation("a", "Repository A", "submitting", "", null, null, false);
        var cancelling = new IndexOperation("a", "Repository A", "running", "Embedding", 1, 5, true, true);

        Assert.False(IndexPresentation.Create(Missing, submitting, false, false).ShowCancel);
        var state = IndexPresentation.Create(Missing, cancelling, false, false);
        Assert.False(state.ShowCancel);
        Assert.Contains("Cancellation requested", state.MainMessage);
    }

    [Fact]
    public void CancellingRemainsAnOwnedActiveBuildWithoutRepeatedCancel()
    {
        var owned = new IndexOperation("a", "Repository A", "cancelling", "Embedding", 4, 10, true);
        var state = IndexPresentation.Create(Missing, owned, false, false);

        Assert.True(owned.Active);
        Assert.True(state.ShowMainStatus);
        Assert.Contains("Repository A", state.SidebarMessage);
        Assert.Contains("Cancelling", state.SidebarMessage);
        Assert.False(state.ShowCancel);
    }

    [Fact]
    public void UncertainModelOperationDoesNotBecomeAnUnknownIndex()
    {
        var oldFailure = new IndexOperation("a", "Repository A", "failure", "", null, null, false);
        var state = IndexPresentation.Create(Missing, oldFailure, false, false, otherUncertain: true);

        Assert.False(state.ShowMainStatus);
        Assert.DoesNotContain("Index outcome unknown", state.MainTitle);
        Assert.False(state.ShowSidebarStatus);
    }

    [Fact]
    public void AnswerInProgressKeepsStopAccessibleEvenWithPriorIndexFailure()
    {
        var oldFailure = new IndexOperation("a", "Repository A", "failure", "", null, null, false);
        var state = IndexPresentation.Create(Missing, oldFailure, false, false, answerInProgress: true);

        Assert.False(state.ShowMainStatus);
    }

    [Fact]
    public void UnknownIndexOutcomeIncludesLimitedGlobalActivityEvidence()
    {
        var unknown = new IndexOperation("a", "Repository A", "unknown", "", null, null, false);
        var state = IndexPresentation.Create(Missing, unknown, true, true);

        Assert.Contains("active", state.SidebarMessage);
        Assert.Contains("does not identify", state.SidebarMessage);
        Assert.Contains("Reconnect cannot resolve", state.SidebarMessage);
    }
}
