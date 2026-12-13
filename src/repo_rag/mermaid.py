"""Extract and locally render Mermaid blocks from retrieved source text."""

from __future__ import annotations

import base64
import json
import re
import secrets
from dataclasses import dataclass

import streamlit as st

_OPENING_FENCE = re.compile(r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_CLOSING_FENCE = re.compile(r"^ {0,3}(?P<fence>`+|~+)[ \t]*$")


@dataclass(frozen=True)
class DiagramPreview:
    label: str
    code: str


def extract_mermaid_blocks(text: str) -> list[str]:
    """Return complete, fenced Mermaid blocks without scanning nested code fences."""
    lines = text.splitlines()
    diagrams = []
    position = 0
    while position < len(lines):
        opening = _OPENING_FENCE.match(lines[position])
        if opening is None:
            position += 1
            continue

        fence = opening.group("fence")
        info = opening.group("info").strip().split(maxsplit=1)
        is_mermaid = bool(info) and info[0].casefold() == "mermaid"
        position += 1
        code = []
        closed = False
        while position < len(lines):
            closing = _CLOSING_FENCE.match(lines[position])
            if (
                closing is not None
                and closing.group("fence")[0] == fence[0]
                and len(closing.group("fence")) >= len(fence)
            ):
                closed = True
                break
            code.append(lines[position])
            position += 1
        if is_mermaid and closed and any(line.strip() for line in code):
            diagrams.append("\n".join(code))
        position += 1
    return diagrams


def build_mermaid_html(diagrams: list[DiagramPreview]) -> str:
    nonce = base64.b64encode(secrets.token_bytes(18)).decode("ascii")
    policy = (
        "default-src 'none'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        "style-src 'unsafe-inline'; img-src 'none'; object-src 'none'; "
        "connect-src 'none'; frame-src 'none'; base-uri 'none'; form-action 'none'"
    )
    payload = base64.b64encode(
        json.dumps(
            [{"label": diagram.label, "code": diagram.code} for diagram in diagrams],
            ensure_ascii=False,
        ).encode("utf-8")
    ).decode("ascii")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<style>
html, body {{ background: #081426; color: #e8f0ff; }}
body {{ font-family: sans-serif; margin: 0; }}
section {{ border-bottom: 1px solid #52647a; padding: 0.5rem 0; }}
h3 {{ font-size: 0.95rem; margin: 0 0 0.5rem; overflow-wrap: anywhere; }}
.preview {{ overflow-x: auto; }}
.preview svg {{ height: auto; max-width: 100%; pointer-events: none; }}
.error {{ color: #ffb4ab; white-space: pre-wrap; }}
.source-details {{ margin: 0.5rem 0; }}
.source-code {{ overflow-wrap: anywhere; white-space: pre-wrap; }}
.screen-reader-only {{
  clip: rect(0, 0, 0, 0);
  clip-path: inset(50%);
  height: 1px;
  overflow: hidden;
  position: absolute;
  white-space: nowrap;
  width: 1px;
}}
</style>
</head>
<body>
<main id="diagrams" aria-live="polite">Rendering Mermaid diagrams...</main>
<script src="/app/static/mermaid.min.js"></script>
<script nonce="{nonce}">
(() => {{
  const encoded = atob("{payload}");
  const bytes = Uint8Array.from(encoded, (character) => character.charCodeAt(0));
  const diagrams = JSON.parse(new TextDecoder().decode(bytes));
  const root = document.getElementById("diagrams");
  const mermaid = window.mermaid;

  if (!mermaid) {{
    root.textContent = "Mermaid renderer is unavailable.";
    return;
  }}

  mermaid.initialize({{
    startOnLoad: false,
    securityLevel: "strict",
    theme: "dark",
    htmlLabels: false,
    maxTextSize: 1000,
    maxEdges: 100,
    suppressErrorRendering: true,
    secure: [
      "securityLevel", "startOnLoad", "htmlLabels", "maxTextSize", "maxEdges",
      "suppressErrorRendering", "theme", "themeCSS", "themeVariables", "fontFamily",
      "layout", "look"
    ]
  }});

  (async () => {{
    for (const [index, diagram] of diagrams.entries()) {{
      const section = document.createElement("section");
      const heading = document.createElement("h3");
      heading.textContent = diagram.label;
      const preview = document.createElement("div");
      preview.className = "preview";
      preview.setAttribute("role", "region");
      preview.setAttribute("aria-label", `Scrollable diagram preview from ${{diagram.label}}`);
      preview.setAttribute("tabindex", "0");
      const details = document.createElement("details");
      details.className = "source-details";
      const summary = document.createElement("summary");
      summary.textContent = "Show diagram source";
      const source = document.createElement("pre");
      source.className = "source-code";
      source.textContent = diagram.code;
      const description = document.createElement("p");
      description.className = "screen-reader-only";
      description.id = `diagram-source-${{index}}`;
      description.textContent = `Diagram source: ${{diagram.code}}`;
      details.append(summary, source);
      section.append(heading, preview, details, description);
      root.append(section);

      if (
        /^\\s*%%\\s*\\{{/m.test(diagram.code) ||
        /^---(?:\\r?\\n|$)/.test(diagram.code.trimStart())
      ) {{
        preview.className = "error";
        preview.textContent = "Configuration directives are not rendered for safety.";
        continue;
      }}

      if (/@\\{{\\s*img\\s*:/i.test(diagram.code)) {{
        preview.className = "error";
        preview.textContent = "Mermaid image nodes are not previewed to prevent external requests.";
        continue;
      }}

      try {{
        const result = await mermaid.render(`repository-diagram-${{index}}`, diagram.code);
        preview.innerHTML = result.svg;
        const svg = preview.querySelector("svg");
        if (svg) {{
          svg.setAttribute("role", "img");
          svg.setAttribute("aria-label", `Mermaid diagram from ${{diagram.label}}`);
          svg.setAttribute("aria-describedby", description.id);
          for (const link of svg.querySelectorAll("a")) {{
            link.removeAttribute("href");
            link.removeAttribute("xlink:href");
            link.setAttribute("tabindex", "-1");
          }}
        }}
      }} catch (error) {{
        preview.className = "error";
        preview.textContent = "Could not render Mermaid diagram: " +
          (error instanceof Error ? error.message : String(error));
      }}
    }}
  }})();
}})();
</script>
</body>
</html>"""


def render_mermaid_previews(diagrams: list[DiagramPreview]) -> None:
    if diagrams:
        st.iframe(
            build_mermaid_html(diagrams),
            height=440,
            tab_index=0,
            alt="Retrieved Mermaid diagrams; source code and citations are shown above.",
        )
