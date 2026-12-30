"""Tests for lists, tables, images, headers and footers in the DOCX parser."""

import struct
import zlib
from io import BytesIO

import docx
import pytest
from docx.document import Document as DocxDocument
from docx.enum.section import WD_SECTION
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt

from docuforge.core.ir import (
    Block,
    Document,
    Heading,
    Image,
    ListBlock,
    Paragraph,
    Table,
    TextBlock,
    text_parts,
)
from docuforge.core.normalize import normalize
from docuforge.errors import InvalidFileError
from docuforge.parsers.base import ParseResult, WarningCode
from docuforge.parsers.docx import DocxParser


def parse(document: DocxDocument) -> ParseResult:
    buffer = BytesIO()
    document.save(buffer)
    return DocxParser().parse(buffer.getvalue())


def clean(result: ParseResult) -> Document:
    return normalize(result.document)


def warnings(result: ParseResult) -> dict[WarningCode, int]:
    return {warning.code: warning.count for warning in result.warnings}


def texts(blocks: tuple[Block, ...]) -> list[str]:
    return [part.text for block in blocks for part in text_parts(block)]


# Lists


def level(number: int, number_format: str, text: str, start: int = 1, extra: str = "") -> str:
    return (
        f'<w:lvl w:ilvl="{number}"><w:start w:val="{start}"/><w:numFmt w:val="{number_format}"/>'
        f'{extra}<w:lvlText w:val="{text}"/></w:lvl>'
    )


def document_with_lists(definitions: str) -> DocxDocument:
    """A document whose list definitions are replaced by raw Word XML."""
    document = docx.Document()
    numbering = document.part.numbering_part.element
    for child in list(numbering):
        numbering.remove(child)
    for child in parse_xml(f"<w:numbering {nsdecls('w')}>{definitions}</w:numbering>"):
        numbering.append(child)
    return document


def add_item(document: DocxDocument, text: str, list_id: int = 1, ilvl: int = 0) -> None:
    properties = document.add_paragraph(text)._p.get_or_add_pPr()
    reference = f'<w:ilvl w:val="{ilvl}"/><w:numId w:val="{list_id}"/>'
    properties.append(parse_xml(f"<w:numPr {nsdecls('w')}>{reference}</w:numPr>"))


CLAUSES = (
    '<w:abstractNum w:abstractNumId="0">'
    + level(0, "decimal", "%1.")
    + level(1, "bullet", "•")
    + level(2, "lowerLetter", "(%3)")
    + "</w:abstractNum>"
    '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
    '<w:num w:numId="2"><w:abstractNumId w:val="0"/>'
    '<w:lvlOverride w:ilvl="0"><w:startOverride w:val="1"/></w:lvlOverride></w:num>'
)


def test_nested_list_keeps_levels_and_kinds() -> None:
    document = document_with_lists(CLAUSES)
    add_item(document, "Payment")
    add_item(document, "By bank transfer", ilvl=1)
    add_item(document, "Delivery")

    (block,) = clean(parse(document)).body

    assert isinstance(block, ListBlock)
    assert [(item.text, item.level, item.ordered) for item in block.items] == [
        ("Payment", 0, True),
        ("By bank transfer", 1, False),
        ("Delivery", 0, True),
    ]


def test_interrupted_list_keeps_its_numbers() -> None:
    document = document_with_lists(CLAUSES)
    add_item(document, "one")
    add_item(document, "two")
    document.add_paragraph("A note between the clauses.")
    add_item(document, "three")

    first, note, second = clean(parse(document)).body

    assert isinstance(first, ListBlock) and isinstance(second, ListBlock)
    assert isinstance(note, Paragraph)
    assert (first.start, second.start) == (1, 3)


def test_new_list_with_a_start_override_begins_again() -> None:
    document = document_with_lists(CLAUSES)
    add_item(document, "one")
    add_item(document, "two")
    add_item(document, "another one", list_id=2)

    first, second = clean(parse(document)).body

    assert isinstance(first, ListBlock) and isinstance(second, ListBlock)
    assert (first.start, second.start) == (1, 1)


def test_list_from_a_paragraph_style() -> None:
    document = docx.Document()
    document.add_paragraph("bullet", style="List Bullet")
    document.add_paragraph("number", style="List Number")

    bullets, numbers = clean(parse(document)).body

    assert isinstance(bullets, ListBlock) and isinstance(numbers, ListBlock)
    assert [bullets.items[0].ordered, numbers.items[0].ordered] == [False, True]


def test_numbering_that_the_ir_cannot_show_is_reported() -> None:
    document = document_with_lists(CLAUSES)
    add_item(document, "lettered", ilvl=2)

    assert warnings(parse(document)) == {WarningCode.NUMBER_STYLE: 1}


def test_numbered_heading_is_a_heading_with_a_warning() -> None:
    definition = (
        '<w:abstractNum w:abstractNumId="0">'
        + level(0, "decimal", "%1.", extra='<w:pStyle w:val="Heading1"/>')
        + '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
    )
    document = document_with_lists(definition)
    heading_style = document.styles["Heading 1"].element.get_or_add_pPr()
    heading_style.append(parse_xml(f'<w:numPr {nsdecls("w")}><w:numId w:val="1"/></w:numPr>'))
    document.add_heading("Scope", level=1)

    result = parse(document)

    assert isinstance(clean(result).body[0], Heading)
    assert warnings(result) == {WarningCode.HEADING_NUMBER: 1}


@pytest.mark.parametrize("list_id", [0, 99])
def test_switched_off_or_missing_list_gives_a_paragraph(list_id: int) -> None:
    document = document_with_lists(CLAUSES)
    add_item(document, "plain", list_id=list_id)

    assert isinstance(clean(parse(document)).body[0], Paragraph)


# Tables


def cells(table: Block) -> list[list[tuple[str, int, int]]]:
    assert isinstance(table, Table)
    return [[(cell.text, cell.colspan, cell.rowspan) for cell in row] for row in table.rows]


def filled_table(document: DocxDocument, rows: int, columns: int) -> docx.table.Table:
    """A table with the texts A, B, C ... row by row."""
    table = document.add_table(rows, columns)
    for number in range(rows * columns):
        table.cell(number // columns, number % columns).text = chr(ord("A") + number)
    return table


def test_order_of_paragraphs_and_tables_is_kept() -> None:
    document = docx.Document()
    document.add_paragraph("before")
    filled_table(document, 1, 2)
    document.add_paragraph("after")

    assert texts(clean(parse(document)).body) == ["before", "A", "B", "after"]


def test_merged_cells() -> None:
    document = docx.Document()
    table = document.add_table(3, 3)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "wide"
    table.cell(0, 2).merge(table.cell(2, 2)).text = "tall"
    table.cell(1, 0).merge(table.cell(2, 1)).text = "block"

    result = parse(document)

    assert cells(clean(result).body[0]) == [
        [("wide", 2, 1), ("tall", 1, 3)],
        [("block", 2, 2)],
        [],
    ]
    assert result.warnings == ()


def test_header_rows() -> None:
    document = docx.Document()
    table = filled_table(document, 2, 1)
    table.rows[0]._tr.get_or_add_trPr().append(parse_xml(f"<w:tblHeader {nsdecls('w')}/>"))

    block = clean(parse(document)).body[0]

    assert isinstance(block, Table)
    assert block.header_rows == 1


def test_uneven_table_is_filled_and_reported() -> None:
    document = docx.Document()
    table = filled_table(document, 2, 3)
    last_row = table.rows[1]._tr
    last_row.remove(last_row.tc_lst[-1])
    last_row.remove(last_row.tc_lst[-1])

    result = parse(document)

    assert cells(clean(result).body[0]) == [
        [("A", 1, 1), ("B", 1, 1), ("C", 1, 1)],
        [("D", 1, 1), ("", 2, 1)],
    ]
    assert warnings(result) == {WarningCode.UNEVEN_TABLE: 1}


def test_cell_paragraphs_become_lines_and_marks_move() -> None:
    document = docx.Document()
    cell = document.add_table(1, 1).cell(0, 0)
    cell.text = "Asha Rao"
    cell.add_paragraph("")
    cell.add_paragraph("Total ").add_run("INR 500").bold = True

    table = clean(parse(document)).body[0]

    assert isinstance(table, Table)
    content = table.rows[0][0]
    assert content.text == "Asha Rao\nTotal INR 500"
    assert [content.text[m.start : m.end] for m in content.marks] == ["INR 500"]


def test_list_and_table_inside_a_cell_keep_their_text() -> None:
    document = docx.Document()
    cell = document.add_table(1, 1).cell(0, 0)
    cell.text = "Items"
    cell.add_paragraph("first", style="List Bullet")
    cell.add_table(1, 2).cell(0, 1).text = "inner"

    result = parse(document)

    assert cells(clean(result).body[0]) == [[("Items\nfirst\ninner", 1, 1)]]
    assert warnings(result) == {WarningCode.CELL_LAYOUT: 2}


def test_enormous_table_is_refused() -> None:
    document = docx.Document()
    cell = filled_table(document, 1, 1).cell(0, 0)._tc
    cell.get_or_add_tcPr().append(parse_xml(f'<w:gridSpan {nsdecls("w")} w:val="99999"/>'))

    with pytest.raises(InvalidFileError, match="columns"):
        parse(document)


# Images


def png(color: int = 0) -> bytes:
    """A real 1 x 1 pixel PNG."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes([0, color])))
        + chunk(b"IEND", b"")
    )


def test_image_is_kept_beside_its_paragraph() -> None:
    document = docx.Document()
    paragraph = document.add_paragraph("Dear ")
    paragraph.add_run().add_picture(BytesIO(png()), width=Pt(72))
    paragraph.add_run("Asha")
    next(paragraph._p.iter(qn("wp:docPr"))).set("descr", "Company logo")

    result = parse(document)
    text, image = clean(result).body

    assert isinstance(text, Paragraph) and isinstance(image, Image)
    assert text.text == "Dear Asha"
    assert (image.width_pt, image.alt) == (72, "Company logo")
    assert result.images == {image.key: png()}
    assert result.warnings == ()


def test_same_image_twice_is_stored_once() -> None:
    document = docx.Document()
    document.add_picture(BytesIO(png(0)))
    document.add_picture(BytesIO(png(0)))
    document.add_picture(BytesIO(png(255)))

    result = parse(document)

    assert len(clean(result).body) == 3
    assert len(result.images) == 2


def test_image_with_false_content_is_not_kept() -> None:
    document = docx.Document()
    document.add_picture(BytesIO(png()))
    for relationship in document.part.rels.values():
        if relationship.reltype.endswith("/image"):
            relationship.target_part._blob = b"<svg onload='alert(1)'/>"

    result = parse(document)

    assert result.images == {}
    assert warnings(result) == {WarningCode.IMAGE: 1}


def test_linked_image_is_not_downloaded() -> None:
    document = docx.Document()
    document.add_picture(BytesIO(png()))
    external = document.part.rels.get_or_add_ext_rel(
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
        "http://example.com/logo.png",
    )
    next(document.element.body.iter(qn("a:blip"))).set(qn("r:embed"), external)

    result = parse(document)

    assert result.images == {}
    assert warnings(result) == {WarningCode.IMAGE: 1}


def test_image_in_a_cell_is_reported() -> None:
    document = docx.Document()
    cell = document.add_table(1, 1).cell(0, 0)
    cell.paragraphs[0].add_run("Logo").add_picture(BytesIO(png()))

    result = parse(document)

    assert texts(clean(result).body) == ["Logo"]
    assert result.images == {}
    assert warnings(result) == {WarningCode.IMAGE: 1}


# Headers and footers


def test_header_and_footer_with_an_image() -> None:
    document = docx.Document()
    document.add_paragraph("Body")
    section = document.sections[0]
    section.header.paragraphs[0].text = "Example Traders"
    section.header.add_paragraph().add_run().add_picture(BytesIO(png()))
    section.footer.paragraphs[0].text = "Thank you"

    result = parse(document)
    ir = clean(result)

    assert texts(ir.header) == ["Example Traders"]
    assert [type(block) for block in ir.header] == [Paragraph, Image]
    assert texts(ir.body) == ["Body"]
    assert texts(ir.footer) == ["Thank you"]
    assert len(result.images) == 1
    assert result.warnings == ()


def test_first_page_header_is_used_when_the_normal_one_is_empty() -> None:
    document = docx.Document()
    section = document.sections[0]
    section.different_first_page_header_footer = True
    section.header.paragraphs[0].text = ""
    section.first_page_header.paragraphs[0].text = "Letterhead"

    result = parse(document)

    assert texts(clean(result).header) == ["Letterhead"]
    assert result.warnings == ()


def test_only_different_headers_are_reported() -> None:
    document = docx.Document()
    document.sections[0].header.paragraphs[0].text = "Part one"
    for text in ("Part one", "Part two"):
        section = document.add_section(WD_SECTION.NEW_PAGE)
        section.header.is_linked_to_previous = False
        section.header.paragraphs[0].text = text

    result = parse(document)

    assert texts(clean(result).header) == ["Part one"]
    assert warnings(result) == {WarningCode.HEADER_FOOTER: 1}


def test_unused_first_page_header_is_ignored() -> None:
    document = docx.Document()
    section = document.sections[0]
    section.header.paragraphs[0].text = "Shown"
    section.first_page_header.paragraphs[0].text = "Not shown"

    result = parse(document)

    assert texts(clean(result).header) == ["Shown"]
    assert result.warnings == ()


# Everything together


def test_every_word_of_a_mixed_document_survives() -> None:
    document = docx.Document()
    document.sections[0].header.paragraphs[0].text = "w1"
    document.add_heading("w2", level=1)
    document.add_paragraph("w3", style="List Number")
    table = document.add_table(2, 2)
    table.cell(0, 0).merge(table.cell(1, 0)).text = "w4"
    table.cell(0, 1).text = "w5"
    table.cell(1, 1).text = "w6"
    document.add_paragraph("w7")
    document.sections[0].footer.paragraphs[0].text = "w8"

    ir = clean(parse(document))

    assert " ".join(text for text in texts(tuple(ir.blocks())) if text) == (
        "w1 w2 w3 w4 w5 w6 w7 w8"
    )
    assert all(isinstance(part, TextBlock) for block in ir.blocks() for part in text_parts(block))
