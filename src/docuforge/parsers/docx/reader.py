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
from docuforge.parsers.docx.fields import (
    OTHER_PAGE_NUMBERS,
    PAGE_NUMBERS,
    OpenField,
    ParagraphText,
)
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
        text = ParagraphText()
        self._read_inline(paragraph, formatting, RunFormat(), text)
        segments = text.segments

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
            page_numbers=tuple(segment.page_numbers),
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
        text: ParagraphText,
    ) -> None:
        """Add the text inside `parent` to the last segment."""
        for child in content(parent):
            tag = child.tag
            if tag == qn("w:t"):
                self._add_text(child.text or "", run, text)
            elif tag in TEXT_FOR_TAG:
                self._add_text(TEXT_FOR_TAG[tag], run, text)
            elif tag == qn("w:br"):
                if child.get(qn("w:type")) == "page":
                    text.segments.append(TextBuilder())
                else:
                    self._add_text("\n", run, text)
            elif tag == qn("w:instrText"):
                if text.fields:
                    text.fields[-1].code += child.text or ""  # Word may split a code in pieces
            elif tag == qn("w:fldChar"):
                self._read_field_marker(child.get(qn("w:fldCharType")), run, text)
            elif tag == qn("w:fldSimple"):  # the short form: code and result in one element
                text.fields.append(OpenField(code=child.get(qn("w:instr"), "")))
                text.fields[-1].start_result(text.last)
                self._read_inline(child, formatting, run, text)
                self._read_field_marker("end", run, text)
            elif tag in GRAPHICS:
                self._read_graphic(child, run, text.last)
            elif tag in UNSUPPORTED:
                self.warnings[UNSUPPORTED[tag]] += 1
            else:
                # A run, or a wrapper around runs. Unknown wrappers are searched, not skipped.
                if tag == qn("w:hyperlink"):
                    self.warnings[WarningCode.LINK_ADDRESS] += 1
                inner = formatting.run_format(child) if tag == qn("w:r") else run
                self._read_inline(child, formatting, inner, text)

    def _read_field_marker(self, kind: str | None, run: RunFormat, text: ParagraphText) -> None:
        if kind == "begin":
            text.fields.append(OpenField())
        elif kind == "separate" and text.fields:
            text.fields[-1].start_result(text.last)
        elif kind == "end" and text.fields:
            self._end_field(text.fields.pop(), run, text)
        # Other markers belong to a field that began in an earlier paragraph, such as a
        # table of contents. Its result is read as normal text.

    def _end_field(self, ended: OpenField, run: RunFormat, text: ParagraphText) -> None:
        kind = PAGE_NUMBERS.get(ended.name)
        if kind is None:
            self.warnings[WarningCode.PAGE_NUMBER] += ended.name in OTHER_PAGE_NUMBERS
            return
        is_split = ended.segment is not None and ended.segment is not text.last
        if text.is_inside_code or is_split:  # for example a calculation: page number - 1
            self.warnings[WarningCode.PAGE_NUMBER] += 1
            return
        if ended.is_hidden or run.hidden:
            return
        start = len(text.last.text) if ended.segment is None else ended.start
        if any(number.end > start for number in text.last.page_numbers):
            self.warnings[WarningCode.PAGE_NUMBER] += 1  # a page number in this one's result
            return
        if not text.last.text[start:].strip():
            # Programs that write DOCX files often leave the result out. Word shows a number.
            self._add_text("1", run, text)
        text.last.add_page_number(start, kind)
        self.warnings[WarningCode.NUMBER_STYLE] += ended.has_number_style

    def _add_text(self, added: str, run: RunFormat, text: ParagraphText) -> None:
        if run.hidden or text.is_inside_code:
            if text.fields:
                text.fields[-1].is_hidden = True
            self.warnings[WarningCode.HIDDEN_TEXT] += bool(added.strip())
            return
        self.warnings[WarningCode.TEXT_EFFECT] += run.has_effect and not added.isspace()
        text.last.add(added, run.kinds, run.font_size_pt, run.color)

    def _read_graphic(self, graphic: BaseOxmlElement, run: RunFormat, text: TextBuilder) -> None:
        if run.hidden:
            return
        has_text = next(graphic.iter(qn("w:txbxContent")), None) is not None
        images, unreadable = read_images(graphic, self._part)
        self.warnings[WarningCode.TEXT_BOX] += has_text
        if not has_text or images:
            self.warnings[WarningCode.IMAGE] += unreadable
        for image in images:
            self.images[image.key] = image.data
            text.add_image(
                Image(id=self._next_id(), key=image.key, width_pt=image.width_pt, alt=image.alt)
            )
