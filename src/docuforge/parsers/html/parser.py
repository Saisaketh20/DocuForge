"""Opens an HTML file. Nothing in it is run, and nothing is downloaded."""

import warnings

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

from docuforge.core.ir import Document
from docuforge.errors import InvalidFileError
from docuforge.parsers.base import ParseResult, WarningCode
from docuforge.parsers.common import to_warnings, used_images
from docuforge.parsers.html.reader import HtmlReader

# BeautifulSoup needs far more memory than the file itself, so many small tags are a risk.
# Counts opening and closing tags. Measured at this limit: a few seconds of work.
MAX_TAGS = 50_000

# XHTML files start like XML. Reading them as HTML is what we want.
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)


class HtmlParser:
    def parse(self, data: bytes) -> ParseResult:
        soup = _open(data)
        reader = HtmlReader()
        document = Document(body=tuple(reader.read(soup)))
        reader.warnings[WarningCode.STYLE_SHEET] += len(soup.select("style, link[rel=stylesheet]"))
        reader.warnings[WarningCode.ENCODING] += soup.contains_replacement_characters
        return ParseResult(
            document=document,
            images=used_images(document.blocks(), reader.images),
            warnings=to_warnings(reader.warnings),
        )


def _open(data: bytes) -> BeautifulSoup:
    tags = data.count(b"<")
    if tags == 0 or data.startswith((b"%PDF", b"PK\x03\x04")):
        raise InvalidFileError("The file is not an HTML document.")
    if tags > MAX_TAGS:
        raise InvalidFileError("The HTML document is too large.")
    try:
        return BeautifulSoup(data, "lxml")
    except Exception as error:  # only the library is inside this block, not our own code
        raise InvalidFileError("The file is not a readable HTML document.") from error
