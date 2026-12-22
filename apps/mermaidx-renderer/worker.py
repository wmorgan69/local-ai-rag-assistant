"""One-shot PNG renderer. The restricted container is the isolation boundary."""

import math
import re
import struct
import sys
import zlib

MAX_SOURCE_BYTES = 4096
MAX_SVG_BYTES = 8 * 1024 * 1024
MAX_PNG_BYTES = 4 * 1024 * 1024
MAX_DIMENSION = 2048
MAX_PIXELS = 4_194_304
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SVG_NAMESPACE = "http://www.w3.org/2000/svg"
ELEMENTS = frozenset(
    "svg g defs title desc path rect circle ellipse line polyline polygon text tspan "
    "textPath marker clipPath mask linearGradient radialGradient stop pattern use "
    "style symbol switch filter feDropShadow feBlend feColorMatrix feComponentTransfer "
    "feComposite feConvolveMatrix feDiffuseLighting feDisplacementMap feDistantLight "
    "feFlood feFuncA feFuncB feFuncG feFuncR feGaussianBlur feMerge feMergeNode "
    "feMorphology feOffset fePointLight feSpecularLighting feSpotLight feTile feTurbulence".split()
)


def validate_svg(svg: str) -> None:
    """Reject unsafe documents without rewriting CSS, URLs or drawing semantics."""
    import tinycss2
    from defusedxml import ElementTree

    try:
        root = ElementTree.fromstring(svg, forbid_dtd=True, forbid_entities=True)
    except Exception as exc:
        raise ValueError("invalid SVG XML") from exc
    if root.tag != f"{{{SVG_NAMESPACE}}}svg":
        raise ValueError("invalid SVG root")

    def fragment(value: str) -> None:
        if not re.fullmatch(r"#[A-Za-z0-9_.:-]+", value):
            raise ValueError("nonlocal SVG reference")

    def tokens(values: list) -> None:
        for token in values:
            if token.type in {"error", "bad-url", "at-keyword"}:
                raise ValueError("invalid or unsupported CSS")
            if token.type == "url":
                fragment(token.value)
            elif token.type == "function":
                name = token.lower_name
                if name == "url":
                    args = [t for t in token.arguments if t.type not in {"whitespace", "comment"}]
                    if len(args) != 1 or args[0].type != "string":
                        raise ValueError("invalid CSS URL")
                    fragment(args[0].value)
                elif name in {
                    "rgb",
                    "rgba",
                    "drop-shadow",
                    "hsl",
                    "hsla",
                    "calc",
                    "min",
                    "max",
                    "clamp",
                    "var",
                    "translate",
                    "translatex",
                    "translatey",
                    "scale",
                    "scalex",
                    "scaley",
                    "rotate",
                    "matrix",
                    "skew",
                    "skewx",
                    "skewy",
                    "cubic-bezier",
                    "steps",
                    "linear-gradient",
                    "radial-gradient",
                    "repeating-linear-gradient",
                    "repeating-radial-gradient",
                    "not",
                    "is",
                    "where",
                    "has",
                    "nth-child",
                    "nth-last-child",
                    "nth-of-type",
                    "nth-last-of-type",
                }:
                    tokens(token.arguments)
                else:
                    raise ValueError("unsupported CSS function")
            elif hasattr(token, "content"):
                tokens(token.content)

    def declarations(css: str) -> None:
        for item in tinycss2.parse_declaration_list(css, skip_comments=True, skip_whitespace=True):
            if item.type != "declaration":
                raise ValueError("unsupported CSS declaration")
            tokens(item.value)

    for element in root.iter():
        if element.tag not in {f"{{{SVG_NAMESPACE}}}{name}" for name in ELEMENTS}:
            raise ValueError("unsupported SVG element")
        for key, value in element.attrib.items():
            if key.startswith("{"):
                if key != "{http://www.w3.org/1999/xlink}href":
                    raise ValueError("unsupported SVG namespace attribute")
                fragment(value)
            elif key.lower().startswith("on") or key.lower() in {"src", "base"}:
                raise ValueError("unsupported SVG attribute")
            elif key == "href":
                fragment(value)
            elif key == "style":
                declarations(value)
            else:
                tokens(tinycss2.parse_component_value_list(value))
        if element.tag == f"{{{SVG_NAMESPACE}}}style":
            for rule in tinycss2.parse_stylesheet(
                element.text or "", skip_comments=True, skip_whitespace=True
            ):
                if (
                    rule.type == "at-rule"
                    and rule.lower_at_keyword == "keyframes"
                    and rule.content is not None
                ):
                    tokens(rule.prelude)
                    for frame in tinycss2.parse_rule_list(
                        rule.content, skip_comments=True, skip_whitespace=True
                    ):
                        if frame.type != "qualified-rule":
                            raise ValueError("unsupported keyframe")
                        tokens(frame.prelude)
                        declarations(tinycss2.serialize(frame.content))
                elif rule.type == "qualified-rule":
                    tokens(rule.prelude)
                    declarations(tinycss2.serialize(rule.content))
                else:
                    raise ValueError("unsupported CSS rule")


def validate_png(png: bytes, width: int, height: int) -> None:
    if len(png) > MAX_PNG_BYTES or not png.startswith(PNG_SIGNATURE):
        raise ValueError("invalid PNG output")
    offset = len(PNG_SIGNATURE)
    seen_header = False
    seen_data = False
    data_ended = False
    while offset + 12 <= len(png):
        length = struct.unpack_from(">I", png, offset)[0]
        end = offset + 12 + length
        if end > len(png):
            raise ValueError("truncated PNG chunk")
        kind = png[offset + 4 : offset + 8]
        chunk = png[offset + 8 : end - 4]
        crc = struct.unpack_from(">I", png, end - 4)[0]
        if zlib.crc32(kind + chunk) != crc:
            raise ValueError("invalid PNG checksum")
        if not seen_header:
            if kind != b"IHDR" or length != 13:
                raise ValueError("invalid PNG header")
            actual_width, actual_height = struct.unpack_from(">II", chunk)
            if (actual_width, actual_height) != (width, height):
                raise ValueError("unexpected PNG dimensions")
            seen_header = True
        elif kind == b"IDAT":
            if data_ended:
                raise ValueError("non-contiguous PNG data")
            seen_data = True
        elif kind == b"IEND":
            if length != 0 or not seen_data or end != len(png):
                raise ValueError("invalid PNG ending")
            return
        else:
            if not (kind[0] & 0x20):
                raise ValueError("unsupported PNG critical chunk")
            if seen_data:
                data_ended = True
        offset = end
    raise ValueError("incomplete PNG output")


def render(source: str) -> bytes:
    source_bytes = source.encode("utf-8", errors="strict")
    if not source_bytes or len(source_bytes) > MAX_SOURCE_BYTES:
        raise ValueError("invalid source size")
    checked_source = source.replace("\ufeff", "")
    if (
        re.search(r"^\s*%%\s*\{", checked_source, re.MULTILINE)
        or re.match(r"^---(?:\r?\n|$)", checked_source.lstrip())
        or re.search(r"@\{\s*img\s*:", checked_source, re.IGNORECASE)
    ):
        raise ValueError("unsupported Mermaid configuration")

    import mermaidx
    import novasvg
    import svg_hush

    diagram = mermaidx.render(
        source,
        config={
            "securityLevel": "strict",
            "htmlLabels": False,
            "maxTextSize": MAX_SOURCE_BYTES,
            "maxEdges": 100,
            "suppressErrorRendering": True,
        },
    )
    svg = diagram.svg()
    if len(svg.encode("utf-8")) > MAX_SVG_BYTES:
        raise ValueError("SVG exceeds renderer limit")
    svg = svg_hush.sanitize(svg, data_url_types=())
    if not isinstance(svg, str) or len(svg.encode("utf-8")) > MAX_SVG_BYTES:
        raise ValueError("sanitized SVG exceeds renderer limit")
    validate_svg(svg)

    document = novasvg.Document.load_from_data(svg)
    if not math.isfinite(document.width) or not math.isfinite(document.height):
        raise ValueError("invalid image dimensions")
    width = math.ceil(document.width)
    height = math.ceil(document.height)
    if (
        width <= 0
        or height <= 0
        or width > MAX_DIMENSION
        or height > MAX_DIMENSION
        or width * height > MAX_PIXELS
    ):
        raise ValueError("image dimensions exceed preview limits")

    png = document.render_to_bitmap(width, height, 0xFFFFFFFF).to_png()
    validate_png(png, width, height)
    return png


def main() -> int:
    try:
        if sys.platform == "linux":
            import resource

            resource.setrlimit(resource.RLIMIT_AS, (384 * 1024 * 1024,) * 2)
            resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
            resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
        source = sys.stdin.buffer.read(MAX_SOURCE_BYTES + 1).decode("utf-8", errors="strict")
        png = render(source)
        if sys.stdout.buffer.write(png) != len(png):
            raise OSError("incomplete PNG write")
        sys.stdout.buffer.flush()
    except Exception as exc:
        print(f"Mermaid renderer failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
