"""Works out the formatting that Word would show, following style inheritance.

Reads the XML directly. python-docx's own properties ignore inheritance, and some raise an
error on valid values that they do not know, such as the alignment "start".
"""

import re
from dataclasses import dataclass

from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement

from docuforge.core.ir import MAX_FONT_SIZE_PT, MAX_LENGTH_PT, Align, MarkKind, Style
from docuforge.parsers.docx.wordxml import children, first_value, is_on

MAX_HEADING_LEVEL = 6

ALIGNMENTS: dict[str | None, Align] = {
    "left": "left",
    "start": "left",
    "center": "center",
    "right": "right",
    "end": "right",
    "both": "justify",
    "distribute": "justify",
}


@dataclass(frozen=True)
class RunFormat:
    """The visible formatting of one run of text."""

    kinds: tuple[MarkKind, ...] = ()
    font_size_pt: float | None = None
    color: str | None = None
    hidden: bool = False
    has_effect: bool = False  # strikethrough, superscript or subscript


class StyleSheet:
    """The styles defined in a DOCX file."""

    def __init__(self, styles: BaseOxmlElement) -> None:
        self._by_id = {style.get(qn("w:styleId")): style for style in styles.iter(qn("w:style"))}
        self.default_paragraph_style = next(
            (
                style_id
                for style_id, style in self._by_id.items()
                if style.get(qn("w:type")) == "paragraph"
                and style.get(qn("w:default")) in ("1", "true", "on")
            ),
            None,
        )

    def chain(self, style_id: str | None) -> list[BaseOxmlElement]:
        """The style, then the style it is based on, and so on."""
        chain: list[BaseOxmlElement] = []
        while (style := self._by_id.get(style_id)) is not None:
            if style in chain:
                break  # a broken file can contain a style based on itself
            chain.append(style)
            style_id = first_value([style], "w:basedOn")
        return chain


class ParagraphFormat:
    """Formatting of one paragraph. The paragraph's own settings win over its styles."""

    def __init__(self, paragraph: BaseOxmlElement, sheet: StyleSheet) -> None:
        own = paragraph.findall(qn("w:pPr"))
        style_id = first_value(own, "w:pStyle") or sheet.default_paragraph_style
        self._sheet = sheet
        self._styles = sheet.chain(style_id)
        self._sources = own + children(self._styles, "w:pPr")

    @property
    def style_ids(self) -> list[str | None]:
        return [style.get(qn("w:styleId")) for style in self._styles]

    @property
    def list_reference(self) -> tuple[str | None, str | None]:
        """The list this paragraph belongs to and its level, as written in the file."""
        settings = children(self._sources, "w:numPr")
        return first_value(settings, "w:numId"), first_value(settings, "w:ilvl")

    @property
    def heading_level(self) -> int | None:
        """1 to 6, or None for body text. Word allows 9 levels, HTML and the IR only 6."""
        outline = first_value(self._sources, "w:outlineLvl")
        if outline is not None and outline.isdecimal():
            level = int(outline) + 1
            return min(level, MAX_HEADING_LEVEL) if level <= 9 else None
        for style in self._styles:
            # Word keeps the English name in the file, whatever language the user sees.
            name = (first_value([style], "w:name") or "").lower()
            if name == "title":
                return 1
            if match := re.fullmatch(r"heading ([1-9])", name):
                return min(int(match[1]), MAX_HEADING_LEVEL)
        return None

    @property
    def page_break_before(self) -> bool:
        return is_on(self._sources, "w:pageBreakBefore")

    def block_style(self, font_size_pt: float | None, color: str | None) -> Style:
        return Style(
            align=ALIGNMENTS.get(first_value(self._sources, "w:jc")),
            font_size_pt=font_size_pt,
            color=color,
            space_before_pt=self._spacing("w:before"),
            space_after_pt=self._spacing("w:after"),
        )

    def _spacing(self, attribute: str) -> float | None:
        value = first_value(self._sources, "w:spacing", attribute)
        return _to_points(value, units_per_point=20, maximum=MAX_LENGTH_PT)

    def run_format(self, run: BaseOxmlElement) -> RunFormat:
        own = run.findall(qn("w:rPr"))
        character_styles = self._sheet.chain(first_value(own, "w:rStyle"))
        sources = own + children([*character_styles, *self._styles], "w:rPr")

        kinds: list[MarkKind] = []
        if is_on(sources, "w:b"):
            kinds.append("bold")
        if is_on(sources, "w:i"):
            kinds.append("italic")
        if first_value(sources, "w:u") not in (None, "none"):
            kinds.append("underline")

        size = _to_points(first_value(sources, "w:sz"), units_per_point=2, maximum=MAX_FONT_SIZE_PT)
        color = (first_value(sources, "w:color") or "").lower()
        return RunFormat(
            kinds=tuple(kinds),
            font_size_pt=size or None,
            color=f"#{color}" if re.fullmatch(r"[0-9a-f]{6}", color) else None,
            hidden=is_on(sources, "w:vanish"),
            has_effect=is_on(sources, "w:strike")
            or is_on(sources, "w:dstrike")
            or first_value(sources, "w:vertAlign") in ("superscript", "subscript"),
        )


def _to_points(value: str | None, units_per_point: int, maximum: float) -> float | None:
    """Convert Word's units. A value the IR would refuse is treated as not set."""
    if value is None or not re.fullmatch(r"[0-9]{1,6}", value):
        return None
    points = int(value) / units_per_point
    return points if points <= maximum else None
