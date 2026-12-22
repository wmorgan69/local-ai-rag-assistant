import importlib.util
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

WORKER_PATH = Path(__file__).parents[3] / "apps" / "mermaidx-renderer" / "worker.py"
SPEC = importlib.util.spec_from_file_location("mermaidx_worker", WORKER_PATH)
assert SPEC is not None and SPEC.loader is not None
worker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worker)


def test_development_requirements_match_renderer_svg_validation_dependencies():
    root = WORKER_PATH.parents[2]
    development = (root / "requirements-dev.txt").read_text(encoding="utf-8").splitlines()
    renderer = (
        (root / "deploy/docker/mermaidx-renderer/requirements.txt")
        .read_text(encoding="utf-8")
        .splitlines()
    )
    for package in ("defusedxml", "tinycss2", "webencodings"):
        pin = next(line.split()[0] for line in renderer if line.startswith(f"{package}=="))
        assert pin in development


@pytest.fixture(autouse=True)
def sanitizer_for_unit_tests(monkeypatch):
    def sanitize(svg, **kwargs):
        if svg == "<svg/>":
            return '<svg xmlns="http://www.w3.org/2000/svg"/>'
        return svg

    monkeypatch.setitem(sys.modules, "svg_hush", SimpleNamespace(sanitize=sanitize))


@pytest.mark.parametrize(
    "source",
    [
        "",
        "a" * 4097,
        '%%{init: {"securityLevel":"loose"}}%%\ngraph TD\nA-->B',
        '\ufeff%%{init: {"securityLevel":"loose"}}%%\ngraph TD\nA-->B',
        "---\nconfig:\n  securityLevel: loose\n---\ngraph TD\nA-->B",
        "\ufeff---\nconfig:\n  securityLevel: loose\n---\ngraph TD\nA-->B",
        'graph TD\nA@{ img: "http://127.0.0.1/image.png" }',
    ],
)
def test_rejects_unsupported_source_before_rendering(monkeypatch, source):
    def unexpected_render(*args, **kwargs):
        pytest.fail("untrusted input reached renderer")

    monkeypatch.setitem(sys.modules, "mermaidx", SimpleNamespace(render=unexpected_render))
    with pytest.raises(ValueError):
        worker.render(source)


@pytest.mark.parametrize("width,height", [(0, 2), (float("nan"), 2), (2049, 1), (1, 8646)])
def test_rejects_invalid_dimensions_before_rasterization(monkeypatch, width, height):
    def unexpected_raster(*args, **kwargs):
        pytest.fail("oversized image reached rasterizer")

    document = SimpleNamespace(width=width, height=height, render_to_bitmap=unexpected_raster)
    monkeypatch.setitem(
        sys.modules,
        "mermaidx",
        SimpleNamespace(render=lambda *_args, **_kwargs: SimpleNamespace(svg=lambda: "<svg/>")),
    )
    monkeypatch.setitem(
        sys.modules,
        "novasvg",
        SimpleNamespace(Document=SimpleNamespace(load_from_data=lambda _: document)),
    )
    with pytest.raises(ValueError):
        worker.render("graph TD\nA-->B")


def test_rasterizes_bounded_dimensions_to_png(monkeypatch):
    sizes = []
    png = make_png(101, 51)
    bitmap = SimpleNamespace(to_png=lambda: png)

    def raster(width, height, background):
        sizes.append((width, height, background))
        return bitmap

    document = SimpleNamespace(width=100.25, height=50.75, render_to_bitmap=raster)
    monkeypatch.setitem(
        sys.modules,
        "mermaidx",
        SimpleNamespace(render=lambda *_args, **_kwargs: SimpleNamespace(svg=lambda: "<svg/>")),
    )
    monkeypatch.setitem(
        sys.modules,
        "novasvg",
        SimpleNamespace(Document=SimpleNamespace(load_from_data=lambda _: document)),
    )
    assert worker.render("graph TD\nA-->B") == png
    assert sizes == [(101, 51, 0xFFFFFFFF)]


def png_chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def make_png(width, height):
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    pixels = zlib.compress((b"\0" + b"\xff" * (width * 4)) * height)
    return (
        worker.PNG_SIGNATURE
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", pixels)
        + png_chunk(b"IEND", b"")
    )


def test_rejects_truncated_corrupted_and_wrong_size_png():
    png = make_png(2, 3)
    for data, width, height in [
        (png[:-1], 2, 3),
        (png[:-1] + bytes([png[-1] ^ 1]), 2, 3),
        (png, 3, 2),
        (png + b"extra", 2, 3),
        (png[:33] + png[8:33] + png[33:], 2, 3),
        (png[:-12] + png_chunk(b"tEXt", b"key\0value") + png_chunk(b"IDAT", b"") + png[-12:], 2, 3),
    ]:
        with pytest.raises(ValueError):
            worker.validate_png(data, width, height)


def test_rejects_oversized_svg_before_parsing(monkeypatch):
    diagram = SimpleNamespace(svg=lambda: "x" * (worker.MAX_SVG_BYTES + 1))
    monkeypatch.setitem(sys.modules, "mermaidx", SimpleNamespace(render=lambda *a, **k: diagram))

    def unexpected_parse(_svg):
        pytest.fail("oversized SVG reached parser")

    monkeypatch.setitem(
        sys.modules,
        "novasvg",
        SimpleNamespace(Document=SimpleNamespace(load_from_data=unexpected_parse)),
    )
    with pytest.raises(ValueError, match="SVG"):
        worker.render("graph TD\nA-->B")


@pytest.mark.parametrize("data", [b"\xff", b"x" * 4097, b'%%{init: {"securityLevel":"loose"}}%%'])
def test_cli_fails_without_emitting_source_or_png(data):
    result = subprocess.run(
        [sys.executable, str(WORKER_PATH)],
        input=data,
        capture_output=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == b""
    assert result.stderr.startswith(b"Mermaid renderer failed (")


@pytest.mark.parametrize(
    "body",
    [
        '<image href="relative.png"/>',
        '<use href="file:///etc/passwd"/>',
        '<use href="//example.com/x"/>',
        '<use href="https://example.com/x"/>',
        '<use href="data:image/png;base64,AA=="/>',
        '<g xml:base="file:///etc/"><use href="#safe"/></g>',
        '<style>@import "relative.css";</style>',
        "<style>g { fill: u\\72l(relative.svg); }</style>",
        '<style>g { fill: url("relative.svg#missing"); }</style>',
        "<g style=\"fill: image-set('relative.png' 1x)\"/>",
        "<script/>",
        "<foreignObject/>",
        '<g onclick="alert(1)"/>',
    ],
)
def test_resource_gate_rejects_unsafe_svg(body):
    with pytest.raises(ValueError):
        worker.validate_svg(
            '<svg xmlns="http://www.w3.org/2000/svg"><g id="safe"/>' + body + "</svg>"
        )


def test_resource_gate_preserves_local_fragments_and_css():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<defs><marker id="arrow"/></defs>'
        '<style>path { marker-end: url("#arrow"); fill: rgb(1, 2, 3); }</style>'
        '<path marker-end="url(#arrow)" style="stroke: red"/>'
        '<path filter="url(#missing)"/></svg>'
    )
    assert worker.validate_svg(svg) is None


def test_multibyte_source_limit_is_in_bytes(monkeypatch):
    monkeypatch.setitem(sys.modules, "mermaidx", SimpleNamespace())
    with pytest.raises(ValueError, match="source size"):
        worker.render("é" * 2049)


def test_svg_gate_rejects_entities():
    with pytest.raises(ValueError):
        worker.validate_svg('<!DOCTYPE svg [<!ENTITY x "secret">]><svg>&x;</svg>')
