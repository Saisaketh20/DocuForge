"""Works out formatting from tags and `style` attributes.

Only a few CSS properties are read, and each value must match a strict pattern. CSS text from
the file is never copied into the IR.
"""

import re
from dataclasses import dataclass, replace
from typing import Self

from bs4 import Tag

from docuforge.core.ir import MAX_FONT_SIZE_PT, MAX_LENGTH_PT, Align, MarkKind, Style

POINTS_PER_UNIT = {"pt": 1.0, "px": 0.75}

BLOCKS = set(
    "address article aside blockquote body caption center dd details dialog div dl dt fieldset "
    "figcaption figure footer form h1 h2 h3 h4 h5 h6 header hr html legend li main nav p pre "
    "section summary tbody td tfoot th thead tr".split()
)
ALIGNMENTS: dict[str, Align] = {
    "left": "left",
    "start": "left",
    "center": "center",
    "right": "right",
    "end": "right",
    "justify": "justify",
}
TAG_KINDS: dict[str, MarkKind] = {
    "b": "bold",
    "strong": "bold",
    "th": "bold",
    "i": "italic",
    "em": "italic",
    "cite": "italic",
    "u": "underline",
    "ins": "underline",
}
# The 16 colour names of HTML 4.
COLOR_NAMES = {
    "black": "#000000",
    "silver": "#c0c0c0",
    "gray": "#808080",
    "white": "#ffffff",
    "maroon": "#800000",
    "red": "#ff0000",
    "purple": "#800080",
    "fuchsia": "#ff00ff",
    "green": "#008000",
    "lime": "#00ff00",
    "olive": "#808000",
    "yellow": "#ffff00",
    "navy": "#000080",
    "blue": "#0000ff",
    "teal": "#008080",
    "aqua": "#00ffff",
}


@dataclass(frozen=True)
class Format:
    """Formatting at one point of the page. Inner tags inherit it, as in a browser."""

    kinds: frozenset[MarkKind] = frozenset()
    align: Align | None = None
    font_size_pt: float | None = None
    color: str | None = None
    space_before_pt: float | None = None
    space_after_pt: float | None = None
    heading_level: int | None = None
    keeps_whitespace: bool = False
    hidden: bool = False
    has_effect: bool = False  # strikethrough, superscript or subscript

    def inside(self, tag: Tag) -> Self:
        """The formatting of the content of `tag`."""
        css = parse_css(_attribute(tag, "style"))
        kinds = set(self.kinds)
        if tag.name in TAG_KINDS:
            kinds.add(TAG_KINDS[tag.name])
        _apply_css_kinds(kinds, css)

        heading = re.fullmatch(r"h([1-6])", tag.name)
        whitespace = css.get("white-space", "")
        is_block = tag.name in BLOCKS
        return replace(
            self,
            kinds=frozenset(kinds),
            align=_align(tag, css) or self.align,
            font_size_pt=to_points(css.get("font-size"), MAX_FONT_SIZE_PT) or self.font_size_pt,
            color=to_color(css.get("color") or _attribute(tag, "color")) or self.color,
            # Spacing belongs to one block. Inline tags keep it, an inner block starts again.
            space_before_pt=to_points(css.get("margin-top"), MAX_LENGTH_PT)
            if is_block
            else self.space_before_pt,
            space_after_pt=to_points(css.get("margin-bottom"), MAX_LENGTH_PT)
            if is_block
            else self.space_after_pt,
            heading_level=int(heading[1]) if heading else self.heading_level,
            keeps_whitespace=(
                whitespace.startswith("pre")
                if whitespace
                else self.keeps_whitespace or tag.name == "pre"
            ),
            hidden=self.hidden or _is_hidden(tag, css),
            has_effect=self.has_effect
            or tag.name in ("s", "strike", "del", "sup", "sub")
            or "line-through" in css.get("text-decoration", ""),
        )

    def block_style(self, font_size_pt: float | None, color: str | None) -> Style:
        return Style(
            align=self.align,
            font_size_pt=font_size_pt,
            color=color,
            space_before_pt=self.space_before_pt,
            space_after_pt=self.space_after_pt,
        )


def parse_css(declarations: str) -> dict[str, str]:
    """`color: Red; margin-top: 4pt` becomes `{"color": "red", "margin-top": "4pt"}`."""
    css: dict[str, str] = {}
    for declaration in declarations.lower().split(";"):
        name, _, value = declaration.partition(":")
        css[name.strip()] = value.replace("!important", "").strip()
    return css


def to_points(length: str | None, maximum: float) -> float | None:
    """Convert `12pt` or `16px`. Other units depend on the page, so they are not read."""
    match = re.fullmatch(r"([0-9]{1,5}(?:\.[0-9]{1,4})?)(pt|px)", length or "")
    if match is None:
        return None
    points = float(match[1]) * POINTS_PER_UNIT[match[2]]
    return points if points <= maximum else None


def to_color(value: str | None) -> str | None:
    value = (value or "").strip().lower()
    if value in COLOR_NAMES:
        return COLOR_NAMES[value]
    if re.fullmatch(r"#[0-9a-f]{6}", value):
        return value
    if re.fullmatch(r"#[0-9a-f]{3}", value):
        return "#" + "".join(digit * 2 for digit in value[1:])
    if match := re.fullmatch(
        r"rgb\(\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*,\s*([0-9]{1,3})\s*\)", value
    ):
        return "#" + "".join(f"{min(int(part), 255):02x}" for part in match.groups())
    return None


def _apply_css_kinds(kinds: set[MarkKind], css: dict[str, str]) -> None:
    weight = css.get("font-weight", "")
    if weight in ("bold", "bolder") or re.fullmatch(r"[6-9]00", weight):
        kinds.add("bold")
    elif weight in ("normal", "lighter") or re.fullmatch(r"[1-5]00", weight):
        kinds.discard("bold")
    slant = css.get("font-style", "")
    if slant in ("italic", "oblique"):
        kinds.add("italic")
    elif slant == "normal":
        kinds.discard("italic")
    if "underline" in css.get("text-decoration", ""):
        kinds.add("underline")


def _align(tag: Tag, css: dict[str, str]) -> Align | None:
    if tag.name == "center":
        return "center"
    # On a table or an image, the `align` attribute moves the box and not the text.
    attribute = "" if tag.name in ("table", "img") else _attribute(tag, "align").lower()
    return ALIGNMENTS.get(css.get("text-align", attribute))


def _is_hidden(tag: Tag, css: dict[str, str]) -> bool:
    return (
        tag.has_attr("hidden")
        or css.get("display") == "none"
        or css.get("visibility") == "hidden"
        or re.fullmatch(r"0(\.0+)?", css.get("opacity", "")) is not None
        or re.fullmatch(r"0(\.0+)?(px|pt|em|rem|%)?", css.get("font-size", "")) is not None
    )


def _attribute(tag: Tag, name: str) -> str:
    value = tag.get(name)
    return value if isinstance(value, str) else ""
