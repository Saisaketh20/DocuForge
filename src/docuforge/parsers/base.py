"""What every parser accepts and returns."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from docuforge.core.ir import Document


class WarningCode(StrEnum):
    """Something in the file that the IR does not hold, or holds in a simpler form."""

    CELL_LAYOUT = "cell_layout"  # a list or table inside a cell became plain lines
    ENCODING = "encoding"  # some characters could not be decoded
    EQUATION = "equation"
    FOOTNOTE = "footnote"
    FORM_CONTROL = "form_control"  # an input box, button or drop-down list
    HEADER_FOOTER = "header_footer"  # another header or footer, for some pages only
    HEADING_NUMBER = "heading_number"  # an automatic number before a heading
    HIDDEN_TEXT = "hidden_text"
    IMAGE = "image"  # an image, chart or drawing that could not be kept
    LINK_ADDRESS = "link_address"  # the text of the link is kept
    NUMBER_STYLE = "number_style"  # numbering such as (a), iv or 1.1 became 1, 2, 3
    PAGE_NUMBER = "page_number"  # one that Word counts in a way the IR cannot describe
    STYLE_SHEET = "style_sheet"  # CSS outside `style` attributes is not read
    SYMBOL = "symbol"
    TEXT_BOX = "text_box"
    TEXT_EFFECT = "text_effect"  # strikethrough, superscript and subscript became plain text
    UNEVEN_TABLE = "uneven_table"  # empty cells were added


@dataclass(frozen=True)
class ParseWarning:
    """Holds a count and never the content, so it is safe to log."""

    code: WarningCode
    count: int


@dataclass(frozen=True)
class ParseResult:
    document: Document  # raw from a parser, clean from services.conversion.read_document
    images: Mapping[str, bytes] = field(default_factory=dict)  # by Image.key
    warnings: tuple[ParseWarning, ...] = ()


class Parser(Protocol):
    def parse(self, data: bytes) -> ParseResult:
        """Read a file. Raises InvalidFileError if it cannot be read."""
        ...
