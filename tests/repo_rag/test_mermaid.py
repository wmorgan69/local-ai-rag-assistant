import base64
import json
import re

from repo_rag.mermaid import (
    DiagramPreview,
    build_mermaid_html,
    extract_mermaid_blocks,
    render_mermaid_previews,
)


def test_extract_mermaid_fences_without_matching_nested_example():
    text = """\
```text
```mermaid
not a diagram
```

~~~Mermaid title="flow"
flowchart LR
  A --> B
~~~~

```mermaid
sequenceDiagram
  Alice->>Bob: Hello
"""

    assert extract_mermaid_blocks(text) == [
        "flowchart LR\n  A --> B",
    ]


def test_build_mermaid_html_encodes_source_and_uses_local_strict_renderer():
    diagram = DiagramPreview(
        "[1] example · docs/flow.md · lines 1-4",
        'flowchart LR\n  A["</script><img src=x>"] --> B',
    )

    html = build_mermaid_html([diagram])
    encoded = re.search(r'const encoded = atob\("([^"]+)"\)', html).group(1)
    payload = json.loads(base64.b64decode(encoded).decode("utf-8"))

    assert payload == [{"label": diagram.label, "code": diagram.code}]
    assert "/app/static/mermaid.min.js" in html
    assert "img-src 'none'" in html
    assert "connect-src 'none'" in html
    nonce = re.search(r"nonce-([^']+)", html).group(1)
    assert f'<script nonce="{nonce}">' in html
    assert "unsafe-inline" not in re.search(r"script-src ([^;]+)", html).group(1)
    assert 'securityLevel: "strict"' in html
    assert 'theme: "dark"' in html
    assert "htmlLabels: false" in html
    assert "suppressErrorRendering: true" in html
    assert 'setAttribute("tabindex", "0")' in html
    assert 'summary.textContent = "Show diagram source"' in html
    assert 'link.removeAttribute("href")' in html
    assert diagram.code not in html
    assert "Configuration directives are not rendered for safety." in html


def test_remote_image_diagrams_are_covered_by_restrictive_resource_policy():
    html = build_mermaid_html(
        [
            DiagramPreview(
                "docs/flow.md",
                'flowchart LR\n  A@{ img: "https://example.invalid/image.png", label: "Remote" }',
            )
        ]
    )
    policy = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)"', html).group(
        1
    )

    assert "img-src 'none'" in policy
    assert "connect-src 'none'" in policy
    assert "object-src 'none'" in policy
    assert "frame-src 'none'" in policy
    assert "Mermaid image nodes are not previewed to prevent external requests." in html


def test_render_uses_focusable_iframe_with_accessible_name(monkeypatch):
    calls = []
    monkeypatch.setattr("repo_rag.mermaid.st.iframe", lambda *args, **kwargs: calls.append(kwargs))

    render_mermaid_previews([DiagramPreview("README.md", "flowchart LR\n  A --> B")])

    assert calls == [
        {
            "height": 440,
            "tab_index": 0,
            "alt": "Retrieved Mermaid diagrams; source code and citations are shown above.",
        }
    ]
