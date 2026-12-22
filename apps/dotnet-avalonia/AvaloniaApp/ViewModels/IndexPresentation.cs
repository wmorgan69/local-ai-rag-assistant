namespace AvaloniaApp.ViewModels;

public sealed record IndexOperation(
    string RepositoryId,
    string RepositoryLabel,
    string State,
    string Phase,
    long? Completed,
    long? Total,
    bool HasJob,
    bool CancelRequested = false,
    string? Error = null)
{
    public bool Active => State is "submitting" or "queued" or "running" or "cancelling";
}

public sealed record IndexPresentation(
    bool ShowSidebarStatus,
    string SidebarMessage,
    bool ShowMainStatus,
    string MainTitle,
    string MainMessage,
    bool ShowCancel)
{
    public static IndexPresentation Create(
        RepositoryItem? selected, IndexOperation? operation, bool globalActive, bool uncertain,
        bool otherUncertain = false, bool answerInProgress = false, bool globalStatusKnown = true)
    {
        var missing = selected is { Available: true, State: "missing" };
        var active = operation?.Active == true;
        var target = operation?.RepositoryLabel ?? "";
        var sidebar = "";
        if (otherUncertain)
            sidebar = globalActive && globalStatusKnown
                ? "The last API check reported an active index build but does not identify its owner or repository."
                : "";
        else if (uncertain)
        {
            sidebar = $"{target} — Index build outcome unknown. Reconnect cannot resolve it. " +
                "Check whether the build is still running and inspect its effects before restarting the desktop.";
            if (globalStatusKnown)
                sidebar += globalActive
                    ? "\nThe API last reported an active index build but does not identify its owner or repository."
                    : "\nThe last API check reported no active index build; this does not establish the outcome.";
        }
        else if (operation is not null && (active || operation.State != "success"))
        {
            var detail = operation.State switch
            {
                "submitting" => "Submitting index build",
                "queued" => "Queued",
                "running" => string.IsNullOrWhiteSpace(operation.Phase) ? "Running" : operation.Phase,
                "cancelling" => string.IsNullOrWhiteSpace(operation.Phase)
                    ? "Cancelling" : $"Cancelling — {operation.Phase}",
                "failure" => $"Index build failed: {operation.Error ?? "The operation failed."}",
                "cancelled" => "Index build cancelled.",
                _ => "Index build outcome unknown. Do not retry until reconciled.",
            };
            if (operation.Completed is >= 0 && operation.Total is > 0 &&
                operation.Completed <= operation.Total && active)
                detail += $" ({operation.Completed} / {operation.Total})";
            if (operation.CancelRequested)
                detail += ". Cancellation requested; it may take time.";
            if (active && !string.IsNullOrWhiteSpace(operation.Error))
                detail += $". {operation.Error}";
            sidebar = $"{target} — {detail}" +
                (operation.HasJob && active ? " (this session)" : "");
        }
        else if (globalActive)
            sidebar = "The last API check reported another active index build. The API does not identify its owner or repository.";

        var showMain = missing && !answerInProgress && !otherUncertain && (active || globalActive || uncertain ||
            (operation is not null && operation.RepositoryId == selected!.Id &&
             operation.State is "failure" or "cancelled" or "unknown"));
        var title = "";
        var message = "";
        if (showMain)
        {
            if (active && operation!.RepositoryId == selected!.Id)
            {
                title = "Building index";
                message = sidebar;
            }
            else if (active)
            {
                title = "Waiting to build index";
                message = $"{selected!.Label}: This session's build for {target} must finish first. " +
                    "The selected repository will be checked afterwards.";
            }
            else if (uncertain)
            {
                title = "Index outcome unknown";
                message = sidebar;
            }
            else if (globalActive)
            {
                title = "Waiting to build index";
                message = $"{selected!.Label}: The last API check reported another active index build. " +
                    "The API does not identify its owner or repository. " +
                    "The selected repository will be checked when it finishes.";
            }
            else
            {
                title = operation!.State == "cancelled" ? "Index build cancelled" : "Index build failed";
                message = sidebar + " Use Build / refresh index to try again.";
            }
        }
        return new IndexPresentation(
            !string.IsNullOrEmpty(sidebar), sidebar, showMain, title, message,
            active && operation!.State != "cancelling" && operation.HasJob && !operation.CancelRequested);
    }
}
