"""Reads the blocks of one part of a DOCX file: the body, a header or a footer.

The text is read by walking the XML, because python-docx's `paragraph.runs` leaves out text
inside links, tracked insertions and content controls.
"""

from collections import Counter
from collections.abc import Callable, Iterator

from docx.opc.part import Part
from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement

from docuforge.core.ir import (
    Block,
    Heading,
    Image,
    ListItem,
    PageBreak,
    Paragraph,
    TableCell,
    TextBlock,
)
from docuforge.parsers.base import WarningCode
from docuforge.parsers.common import ListEntry, Piece, TextBuilder, group_lists, to_cell
from docuforge.parsers.docx.images import read_images
from docuforge.parsers.docx.numbering import ListPosition, Numbering
from docuforge.parsers.docx.styles import ParagraphFormat, RunFormat, StyleSheet
from docuforge.parsers.docx.tables import TableReader
from docuforge.parsers.docx.wordxml import content

TEXT_FOR_TAG = {
    qn("w:tab"): "\t",
    qn("w:ptab"): "\t",
    qn("w:cr"): "\n",
    qn("w:noBreakHyphen"): "-",
}
GRAPHICS = {qn("w:drawing"), qn("w:pict"), qn("w:object")}
UNSUPPORTED = {
    qn("w:footnoteReference"): WarningCode.FOOTNOTE,
    qn("w:endnoteReference"): WarningCode.FOOTNOTE,
    qn("w:sym"): WarningCode.SYMBOL,
    qn("m:oMath"): WarningCode.EQUATION,
    qn("m:oMathPara"): WarningCode.EQUATION,
}
PAGE_FIELDS = {"PAGE", "NUMPAGES"}


class PartReader:
    def __init__(
        self,
        part: Part,
        styles: StyleSheet,
        numbering: Numbering,
        next_id: Callable[[], str],
    ) -> None:
        self.warnings: Counter[WarningCode] = Counter()
        self.images: dict[str, bytes] = {}
        self._part = part
        self._styles = styles
        self._numbering = numbering
        self._next_id = next_id

    def read(self, container: BaseOxmlElement) -> list[Block]:
        return list(group_lists(self._read_pieces(container), self._next_id))

    # Blocks

    def _read_pieces(self, container: BaseOxmlElement) -> Iterator[Piece]:
        for child in content(container):
            if child.tag == qn("w:p"):
                yield from self._read_paragraph(child)
            elif child.tag == qn("w:tbl"):
                yield from self._read_table(child)
            else:
                yield from self._read_pieces(child)  # a wrapper, such as a content control

    def _read_table(self, table: BaseOxmlElement) -> Iterator[Block]:
        result = TableReader(self._next_id, self._read_cell).read(table)
        self.warnings[WarningCode.UNEVEN_TABLE] += result.is_uneven
        self.warnings[WarningCode.HIDDEN_TEXT] += result.hidden_cells
        if result.table is not None:
            yield result.table

    def _read_cell(self, cell: BaseOxmlElement) -> TableCell:
        return to_cell(self.read(cell), self._next_id(), self.warnings)

    # Paragraphs

    def _read_paragraph(self, paragraph: BaseOxmlElement) -> Iterator[Piece]:
        formatting = ParagraphFormat(paragraph, self._styles)
        position = self._numbering.next_position(formatting)
        segments = [TextBuilder()]
        self._read_inline(paragraph, formatting, RunFormat(), segments)

        if formatting.page_break_before:
            yield PageBreak(id=self._next_id())
        # Only one part of a paragraph split by a page break may carry the list number.
        numbered = next((n for n, segment in enumerate(segments) if segment.text.strip()), 0)
        for number, segment in enumerate(segments):
            if number > 0:
                yield PageBreak(id=self._next_id())
            yield from segment.images_before
            yield self._to_piece(segment, formatting, position if number == numbered else None)
            yield from segment.images_after

    def _to_piece(
        self, segment: TextBuilder, formatting: ParagraphFormat, position: ListPosition | None
    ) -> Piece:
        level = formatting.heading_level
        base = TextBlock(
            id=self._next_id(),
            text=segment.text,
            style=formatting.block_style(segment.font_size_pt, segment.color),
            marks=tuple(segment.marks),
        )
        if level is not None:
            if position is not None and position.ordered:
                self.warnings[WarningCode.HEADING_NUMBER] += 1
            return Heading(**dict(base), level=level)
        if position is not None:
            if position.ordered and not position.is_plain_number:
                self.warnings[WarningCode.NUMBER_STYLE] += 1
            item = ListItem(**dict(base), level=position.level, ordered=position.ordered)
            return ListEntry(item, position.list_id, position.top_number)
        return Paragraph(**dict(base))

    def _read_inline(
        self,
        parent: BaseOxmlElement,
        formatting: ParagraphFormat,
        run: RunFormat,
        segments: list[TextBuilder],
    ) -> None:
        """Add the text inside `parent` to the last segment."""
        for child in content(parent):
            tag = child.tag
            if tag == qn("w:t"):
                self._add_text(child.text or "", run, segments)
            elif tag in TEXT_FOR_TAG:
                self._add_text(TEXT_FOR_TAG[tag], run, segments)
            elif tag == qn("w:br"):
                if child.get(qn("w:type")) == "page":
                    segments.append(TextBuilder())
                else:
                    self._add_text("\n", run, segments)
            elif tag == qn("w:instrText"):
                self._check_field(child.text)  # a code such as PAGE. Its result is separate text
            elif tag in GRAPHICS:
                self._read_graphic(child, run, segments)
            elif tag in UNSUPPORTED:
                self.warnings[UNSUPPORTED[tag]] += 1
            else:
                # A run, or a wrapper around runs. Unknown wrappers are searched, not skipped.
                if tag == qn("w:hyperlink"):
                    self.warnings[WarningCode.LINK_ADDRESS] += 1
                elif tag == qn("w:fldSimple"):
                    self._check_field(child.get(qn("w:instr")))
                inner = formatting.run_format(child) if tag == qn("w:r") else run
                self._read_inline(child, formatting, inner, segments)

    def _check_field(self, code: str | None) -> None:
        if code and code.split()[:1] and code.split()[0].upper() in PAGE_FIELDS:
            self.warnings[WarningCode.PAGE_NUMBER] += 1

    def _add_text(self, text: str, run: RunFormat, segments: list[TextBuilder]) -> None:
        if run.hidden:
            if not text.isspace():
                self.warnings[WarningCode.HIDDEN_TEXT] += 1
            return
        self.warnings[WarningCode.TEXT_EFFECT] += run.has_effect and not text.isspace()
        segments[-1].add(text, run.kinds, run.font_size_pt, run.color)

    def _read_graphic(
        self, graphic: BaseOxmlElement, run: RunFormat, segments: list[TextBuilder]
    ) -> None:
        if run.hidden:
            return
        has_text = next(graphic.iter(qn("w:txbxContent")), None) is not None
        images, unreadable = read_images(graphic, self._part)
        self.warnings[WarningCode.TEXT_BOX] += has_text
        if not has_text or images:
            self.warnings[WarningCode.IMAGE] += unreadable
        for image in images:
            self.images[image.key] = image.data
            segments[-1].add_image(
                Image(id=self._next_id(), key=image.key, width_pt=image.width_pt, alt=image.alt)
            )
