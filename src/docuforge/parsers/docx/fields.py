"""Word fields: text that Word works out by itself, such as a page number.

A field is a code, such as PAGE, and the result that Word last showed. In the file it is
spread over markers: begin, the code, separate, the result, end. Fields can be nested.
"""

import re
from dataclasses import dataclass, field

from docuforge.core.ir import PageNumberKind
from docuforge.parsers.common import TextBuilder

PAGE_NUMBERS: dict[str, PageNumberKind] = {"PAGE": "current", "NUMPAGES": "total"}

# Page numbers that the IR cannot describe: the page of a bookmark, the pages in a section.
OTHER_PAGE_NUMBERS = {"PAGEREF", "SECTIONPAGES"}

PLAIN_FORMATS = {"MERGEFORMAT", "CHARFORMAT", "ARABIC"}


@dataclass
class OpenField:
    """A field whose end has not been read yet."""

    code: str = ""
    segment: TextBuilder | None = None  # where the result is written, once it has started
    start: int = 0  # position in that text where the result starts
    is_hidden: bool = False

    def start_result(self, segment: TextBuilder) -> None:
        self.segment = segment
        self.start = len(segment.text)

    @property
    def name(self) -> str:
        """PAGE for the code ` PAGE \\* MERGEFORMAT `."""
        match = re.match(r"\s*([A-Za-z]+)", self.code)
        return match[1].upper() if match else ""

    @property
    def has_number_style(self) -> bool:
        """Whether the code asks for something like iv or D instead of 4."""
        formats = re.findall(r"\\\*\s*(\w+)", self.code)
        return any(name.upper() not in PLAIN_FORMATS for name in formats)


@dataclass
class ParagraphText:
    """The text of one paragraph while it is read. A page break starts a new segment."""

    segments: list[TextBuilder] = field(default_factory=lambda: [TextBuilder()])
    fields: list[OpenField] = field(default_factory=list)  # the innermost one is last

    @property
    def last(self) -> TextBuilder:
        return self.segments[-1]

    @property
    def is_inside_code(self) -> bool:
        """Word shows the result of a field, never its code."""
        return any(open_field.segment is None for open_field in self.fields)
