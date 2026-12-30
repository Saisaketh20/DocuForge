"""Works out list levels and numbers.

A DOCX file does not contain the numbers a reader sees. A paragraph names a list (`w:num`),
which points to a definition (`w:abstractNum`) with a format and a start for each level.
The numbers appear only by counting paragraphs in order, as Word does.
"""

import re
from dataclasses import dataclass

from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement

from docuforge.parsers.docx.styles import ParagraphFormat, StyleSheet
from docuforge.parsers.docx.wordxml import children, first_value, to_int

MAX_LEVEL = 8


@dataclass(frozen=True)
class ListPosition:
    list_id: str
    level: int
    ordered: bool
    top_number: int  # number of this item, or of the next top-level item if this is nested
    is_plain_number: bool  # shown as "1", "1." or "1)", and not as "(a)", "iv" or "1.1"


class Numbering:
    """Counts list items. Call `next_position` once per paragraph, in document order."""

    def __init__(self, definitions: BaseOxmlElement | None, styles: StyleSheet) -> None:
        sources = [] if definitions is None else [definitions]
        self._lists = {num.get(qn("w:numId")): num for num in children(sources, "w:num")}
        self._definitions = {
            definition.get(qn("w:abstractNumId")): definition
            for definition in children(sources, "w:abstractNum")
        }
        self._styles = styles
        self._counts: dict[str | None, dict[int, int]] = {}  # by definition, then level
        self._started: set[str] = set()

    def next_position(self, formatting: ParagraphFormat) -> ListPosition | None:
        """The position of this paragraph in its list, or None if it is not in one."""
        list_id, level_text = formatting.list_reference
        if list_id is None or list_id not in self._lists:
            return None  # list "0" does not exist: it is Word's way to switch a list off
        definition_id, definition = self._definition(list_id)
        level = min(
            to_int(level_text, default=_level_for_style(definition, formatting.style_ids)),
            MAX_LEVEL,
        )
        settings = self._level_settings(list_id, definition, level)
        number_format = first_value(settings, "w:numFmt")
        if number_format == "none":
            return None

        counts = self._count(list_id, definition_id, definition, level)
        start = to_int(
            first_value(self._level_settings(list_id, definition, 0), "w:start"), default=1
        )
        shown_as = first_value(settings, "w:lvlText") or ""
        return ListPosition(
            list_id=list_id,
            level=level,
            ordered=number_format not in (None, "bullet"),
            top_number=counts[0] if level == 0 else counts.get(0, start - 1) + 1,
            is_plain_number=number_format == "decimal"
            and re.fullmatch(r"%[1-9][.)]?", shown_as) is not None,
        )

    def _count(
        self,
        list_id: str,
        definition_id: str | None,
        definition: list[BaseOxmlElement],
        level: int,
    ) -> dict[int, int]:
        """Count one item. Lists that share a definition continue each other's numbers."""
        counts = self._counts.setdefault(definition_id, {})
        if list_id not in self._started:
            self._started.add(list_id)
            for override in children([self._lists[list_id]], "w:lvlOverride"):
                restart = first_value([override], "w:startOverride")
                if restart is not None:
                    overridden = to_int(override.get(qn("w:ilvl")), default=0)
                    counts[overridden] = to_int(restart, default=1) - 1
        settings = self._level_settings(list_id, definition, level)
        start = to_int(first_value(settings, "w:start"), default=1)
        counts[level] = counts.get(level, start - 1) + 1
        for deeper in [other for other in counts if other > level]:
            del counts[deeper]  # a new item restarts the levels below it
        return counts

    def _definition(self, list_id: str) -> tuple[str | None, list[BaseOxmlElement]]:
        """The definition of a list. It may point to a style that names the real list."""
        definition_id = first_value([self._lists[list_id]], "w:abstractNumId")
        definition = self._definitions.get(definition_id)
        link = None if definition is None else first_value([definition], "w:numStyleLink")
        if link is not None:
            properties = children(self._styles.chain(link), "w:pPr")
            linked_id = first_value(children(properties, "w:numPr"), "w:numId")
            if linked_id in self._lists:
                definition_id = first_value([self._lists[linked_id]], "w:abstractNumId")
                definition = self._definitions.get(definition_id)
        return definition_id, [] if definition is None else [definition]

    def _level_settings(
        self, list_id: str, definition: list[BaseOxmlElement], level: int
    ) -> list[BaseOxmlElement]:
        """Settings of one level. The list's own settings win over its definition."""
        overrides = children([self._lists[list_id]], "w:lvlOverride")
        return [
            settings
            for settings in children([*overrides, *definition], "w:lvl")
            if settings.get(qn("w:ilvl")) == str(level)
        ]


def _level_for_style(definition: list[BaseOxmlElement], style_ids: list[str | None]) -> int:
    """A style can leave out its level. The definition then says which style each level uses."""
    for settings in children(definition, "w:lvl"):
        if first_value([settings], "w:pStyle") in style_ids:
            return to_int(settings.get(qn("w:ilvl")), default=0)
    return 0
