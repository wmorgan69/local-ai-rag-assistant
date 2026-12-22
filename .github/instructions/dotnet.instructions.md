---
applyTo: "apps/dotnet-avalonia/**,tests/apps/dotnet-avalonia/**"
---

# .NET and Avalonia rules

The [.NET Avalonia frontend](../../docs/plans/frontends/dotnet-avalonia-desktop-spec.md)
is partially implemented and deployed locally with Podman; consult its
specification for remaining validation limits. Use the
[Streamlit behavior baseline](../../docs/plans/frontends/streamlit-behavior-baseline.md)
and current API contract for parity.

- Use MVVM and Avalonia bindings to separate views, presentation state and API
  access. Follow established project conventions once implemented; avoid
  duplicating Python RAG workflows in the frontend.
- Keep API calls asynchronous and the UI responsive. Update bound state on
  the UI thread, handle cancellation and job/session expiry explicitly, and
  never present an uncertain or failed operation as a success.
- Use the authenticated local API; do not access repository files, indexes
  or Ollama directly from the frontend. Protect credentials and do not put
  them in logs, URLs, source files or UI assets.
- Treat repository excerpts and model output as untrusted. Preserve source
  provenance and warnings, prevent active content or unexpected network access,
  and isolate any Mermaid preview as specified in the frontend plan.
- Pin and review dependencies and images when adding them. Test behavior and
  failure cases with deterministic API fixtures; do not require a live model
  for ordinary tests. Apply the shared testing and documentation guidance.
