"""Opens a DOCX file and puts the body, header and footer together."""

from collections import Counter
from collections.abc import Iterator
from io import BytesIO
from itertools import count
from typing import Literal
from zipfile import ZipFile

import docx
from docx.document import Document as DocxDocument
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.opc.part import Part
from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement

from docuforge.core.ir import Block, Document, Image, text_parts
from docuforge.errors import InvalidFileError
from docuforge.parsers.base import ParseResult, WarningCode
from docuforge.parsers.common import to_warnings, used_images
from docuforge.parsers.docx.numbering import Numbering
from docuforge.parsers.docx.reader import PartReader
from docuforge.parsers.docx.styles import StyleSheet
from docuforge.parsers.docx.wordxml import first_value, is_on

MAX_UNPACKED_BYTES = 100 * 1024 * 1024

# Old .doc files and password-protected .docx files both start with this.
OLE_SIGNATURE = bytes.fromhex("d0cf11e0a1b11ae1")


class DocxParser:
    def parse(self, data: bytes) -> ParseResult:
        return _DocumentReader(_open(data)).read()


def _open(data: bytes) -> DocxDocument:
    if data.startswith(OLE_SIGNATURE):
        raise InvalidFileError(
            "The file is password-protected or in the old .doc format. "
            "Remove the password or save it as .docx."
        )
    try:
        _check_unpacked_size(data)
        document = docx.Document(BytesIO(data))
        is_complete = document.element.body is not None and document.styles.element is not None
    except InvalidFileError:
        raise
    except Exception as error:
        # python-docx fails in many different ways on damaged files. Only opening the file is
        # inside this block, so a bug in our own reading code is not hidden.
        raise InvalidFileError("The file is not a readable DOCX document.") from error
    if not is_complete:
        raise InvalidFileError("The DOCX document has no content.")
    return document


def _check_unpacked_size(data: bytes) -> None:
    """Refuse a zip bomb. zipfile never unpacks more than the size that an entry states."""
    with ZipFile(BytesIO(data)) as archive:
        unpacked = sum(entry.file_size for entry in archive.infolist())
    if unpacked > MAX_UNPACKED_BYTES:
        raise InvalidFileError("The file is too large when unpacked.")


class _DocumentReader:
    """Reads one document. The body and each header or footer are separate parts of the file."""

    def __init__(self, document: DocxDocument) -> None:
        self._part = document.part
        self._body = document.element.body
        self._styles = StyleSheet(document.styles.element)
        self._numbers = count(1)
        self._warnings: Counter[WarningCode] = Counter()
        self._images: dict[str, bytes] = {}

    def read(self) -> ParseResult:
        reader = self._part_reader(self._part)
        body = reader.read(self._body)
        self._keep(reader)
        document = Document(
            header=tuple(self._read_repeated("header")),
            body=tuple(body),
            footer=tuple(self._read_repeated("footer")),
        )
        self._warnings[WarningCode.PAGE_NUMBER] += _counts_pages_differently(document, self._body)
        return ParseResult(
            document=document,
            images=used_images(document.blocks(), self._images),
            warnings=to_warnings(self._warnings),
        )

    def _next_id(self) -> str:
        """A temporary id. The normalizer assigns the final ones."""
        return f"b{next(self._numbers)}"

    def _part_reader(self, part: Part) -> PartReader:
        numbering = Numbering(_related(self._part, RELATIONSHIP_TYPE.NUMBERING), self._styles)
        return PartReader(part, self._styles, numbering, self._next_id)

    def _keep(self, reader: PartReader) -> None:
        self._warnings.update(reader.warnings)
        self._images.update(reader.images)

    def _read_repeated(self, kind: Literal["header", "footer"]) -> list[Block]:
        """The first header or footer with content. Any that differ from it are reported."""
        kept: list[Block] = []
        for part in self._repeated_parts(kind):
            reader = self._part_reader(part)
            blocks = reader.read(part.element)
            if not _visible_content(blocks):
                continue
            if not kept:
                kept = blocks
                self._keep(reader)
            elif _visible_content(blocks) != _visible_content(kept):
                self._warnings[WarningCode.HEADER_FOOTER] += 1
        return kept

    def _repeated_parts(self, kind: str) -> Iterator[Part]:
        """Headers or footers that Word would show, in the order of the document."""
        settings = _related(self._part, RELATIONSHIP_TYPE.SETTINGS)
        uses_even = settings is not None and is_on([settings], "w:evenAndOddHeaders")
        seen: set[str | None] = set()
        for section in self._body.iter(qn("w:sectPr")):
            shown = {"default": True, "first": is_on([section], "w:titlePg"), "even": uses_even}
            references = {
                reference.get(qn("w:type")): reference.get(qn("r:id"))
                for reference in section.findall(qn(f"w:{kind}Reference"))
            }
            for page_type, is_shown in shown.items():
                reference = references.get(page_type)
                relationship = self._part.rels.get(reference)
                if not is_shown or relationship is None or reference in seen:
                    continue
                seen.add(reference)
                if not relationship.is_external and hasattr(relationship.target_part, "element"):
                    yield relationship.target_part


def _related(part: Part, relationship_type: str) -> BaseOxmlElement | None:
    """The XML of a part that may be missing, such as the list definitions."""
    for relationship in part.rels.values():
        if relationship.reltype == relationship_type and not relationship.is_external:
            return getattr(relationship.target_part, "element", None)
    return None


def _counts_pages_differently(document: Document, body: BaseOxmlElement) -> bool:
    """Whether page numbers are shown and do not simply run 1, 2, 3 through the document."""
    parts = (part for block in document.blocks() for part in text_parts(block))
    if not any(number.kind == "current" for part in parts for number in part.page_numbers):
        return False
    for position, section in enumerate(body.iter(qn("w:sectPr"))):
        style = first_value([section], "w:pgNumType", "w:fmt")
        start = first_value([section], "w:pgNumType", "w:start")
        restarts = start is not None and (position > 0 or start != "1")
        if restarts or style not in (None, "decimal"):
            return True
    return False


def _visible_content(blocks: list[Block]) -> list[str]:
    """Texts and image keys, to compare two headers and to see whether one is empty."""
    texts = [part.text.strip() for block in blocks for part in text_parts(block)]
    images = [block.key for block in blocks if isinstance(block, Image)]
    return [value for value in texts + images if value]
