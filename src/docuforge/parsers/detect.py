"""Chooses a parser from the content of a file. The extension is never trusted."""

import re

from docuforge.errors import InvalidFileError
from docuforge.parsers.base import Parser
from docuforge.parsers.docx import DocxParser
from docuforge.parsers.html import HtmlParser

ZIP_SIGNATURE = b"PK\x03\x04"  # a DOCX file is a ZIP file
OLE_SIGNATURE = bytes.fromhex("d0cf11e0a1b11ae1")  # DocxParser explains what to do with these
PDF_SIGNATURE = b"%PDF"
UTF16_MARKS = (b"\xff\xfe", b"\xfe\xff")


def parser_for(data: bytes) -> Parser:
    if data.startswith((ZIP_SIGNATURE, OLE_SIGNATURE)):
        return DocxParser()
    if data.startswith(PDF_SIGNATURE):
        raise InvalidFileError("PDF files are not supported yet. Use DOCX or HTML.")
    if _looks_like_html(data):
        return HtmlParser()
    raise InvalidFileError("The file type is not supported. Use DOCX or HTML.")


def _looks_like_html(data: bytes) -> bool:
    if data.startswith(UTF16_MARKS):
        return b"<" in data
    # Binary files such as images contain zero bytes, and text files do not.
    return b"\x00" not in data and re.search(rb"<[a-zA-Z!?]", data) is not None
