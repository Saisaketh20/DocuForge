"""From an uploaded file to clean IR."""

from dataclasses import replace

from docuforge.core.normalize import normalize
from docuforge.parsers.base import ParseResult
from docuforge.parsers.detect import parser_for


def read_document(data: bytes) -> ParseResult:
    """Parse and normalize a file. Raises InvalidFileError if it cannot be read."""
    result = parser_for(data).parse(data)
    return replace(result, document=normalize(result.document))
