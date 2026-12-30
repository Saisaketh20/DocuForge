"""Tests for the text part of the DOCX parser. Every document is invented and built here."""

from collections.abc import Callable
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

import docx
import pytest
from docx.document import Document as DocxDocument
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_BREAK
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Pt, RGBColor

from docuforge.core.ir import Block, Heading, PageBreak, Paragraph, Style, TextBlock
from docuforge.core.normalize import normalize
from docuforge.errors import InvalidFileError
from docuforge.parsers.base import ParseResult, WarningCode
from docuforge.parsers.docx import DocxParser
from docuforge.parsers.docx.parser import MAX_UNPACKED_BYTES, OLE_SIGNATURE

MC = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'


def parse(document: DocxDocument) -> ParseResult:
    buffer = BytesIO()
    document.save(buffer)
    return DocxParser().parse(buffer.getvalue())


def parse_blocks(document: DocxDocument) -> tuple[Block, ...]:
    return normalize(parse(document).document).body


def parse_xml_paragraph(inner_xml: str) -> ParseResult:
    """Parse a document with one paragraph written as raw Word XML."""
    document = docx.Document()
    paragraph = parse_xml(f"<w:p {nsdecls('w', 'm')} {MC}>{inner_xml}</w:p>")
    document.element.body.insert(0, paragraph)
    return parse(document)


def texts(result: ParseResult) -> list[str]:
    blocks = normalize(result.document).body
    return [block.text for block in blocks if isinstance(block, TextBlock)]


def warnings(result: ParseResult) -> dict[WarningCode, int]:
    return {warning.code: warning.count for warning in result.warnings}


def marked_text(block: Block) -> list[tuple[str, str]]:
    assert isinstance(block, TextBlock)
    return [(mark.kind, block.text[mark.start : mark.end]) for mark in block.marks]


# Text and formatting


def test_headings_and_paragraphs() -> None:
    document = docx.Document()
    document.add_heading("Payment reminder", level=0)  # python-docx uses the Title style
    document.add_heading("Details", level=2)
    document.add_heading("Deep", level=9)
    document.add_paragraph("Dear Asha Rao,")

    blocks = parse_blocks(document)

    assert [(type(b), b.text) for b in blocks if isinstance(b, TextBlock)] == [
        (Heading, "Payment reminder"),
        (Heading, "Details"),
        (Heading, "Deep"),
        (Paragraph, "Dear Asha Rao,"),
    ]
    assert [b.level for b in blocks if isinstance(b, Heading)] == [1, 2, 6]


def test_custom_style_based_on_a_heading_is_a_heading() -> None:
    document = docx.Document()
    style = document.styles.add_style("Clause", WD_STYLE_TYPE.PARAGRAPH)
    style.base_style = document.styles["Heading 3"]
    document.add_paragraph("Payment terms", style="Clause")

    (block,) = parse_blocks(document)

    assert isinstance(block, Heading)
    assert block.level == 3


def test_text_split_over_runs_becomes_one_text_with_merged_marks() -> None:
    document = docx.Document()
    paragraph = document.add_paragraph("Dear ")
    for piece in ("As", "ha ", "Rao"):
        paragraph.add_run(piece).bold = True
    paragraph.add_run(", hello ")
    run = paragraph.add_run("again")
    run.italic = True
    run.underline = True

    (block,) = parse_blocks(document)

    assert isinstance(block, Paragraph)
    assert block.text == "Dear Asha Rao, hello again"
    assert marked_text(block) == [
        ("bold", "Asha Rao"),
        ("italic", "again"),
        ("underline", "again"),
    ]


def test_bold_is_inherited_from_styles_and_can_be_switched_off() -> None:
    document = docx.Document()
    base = document.styles.add_style("Loud", WD_STYLE_TYPE.PARAGRAPH)
    base.font.bold = True
    child = document.styles.add_style("Louder", WD_STYLE_TYPE.PARAGRAPH)
    child.base_style = base
    paragraph = document.add_paragraph("bold ", style="Louder")
    paragraph.add_run("plain").bold = False

    (block,) = parse_blocks(document)

    assert marked_text(block) == [("bold", "bold ")]


def test_block_style() -> None:
    document = docx.Document()
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(6)
    paragraph.paragraph_format.space_after = Pt(12)
    for text in ("one ", "two"):
        run = paragraph.add_run(text)
        run.font.size = Pt(10.5)
        run.font.color.rgb = RGBColor(0x1A, 0x2B, 0x3C)

    (block,) = parse_blocks(document)

    assert isinstance(block, Paragraph)
    assert block.style == Style(
        font_size_pt=10.5, color="#1a2b3c", space_before_pt=6, space_after_pt=12
    )


def test_font_size_is_not_set_when_runs_differ() -> None:
    document = docx.Document()
    paragraph = document.add_paragraph()
    paragraph.add_run("small").font.size = Pt(8)
    paragraph.add_run("large").font.size = Pt(20)

    (block,) = parse_blocks(document)

    assert isinstance(block, Paragraph)
    assert block.style.font_size_pt is None


@pytest.mark.parametrize(
    ("word_value", "expected"),
    [("start", "left"), ("center", "center"), ("end", "right"), ("both", "justify"), ("?", None)],
)
def test_alignment(word_value: str, expected: str | None) -> None:
    result = parse_xml_paragraph(
        f'<w:pPr><w:jc w:val="{word_value}"/></w:pPr><w:r><w:t>Hi</w:t></w:r>'
    )

    block = normalize(result.document).body[0]
    assert isinstance(block, Paragraph)
    assert block.style.align == expected


def test_impossible_style_values_are_ignored() -> None:
    result = parse_xml_paragraph(
        '<w:pPr><w:spacing w:before="-40" w:after="999999"/></w:pPr>'
        '<w:r><w:rPr><w:sz w:val="0"/><w:color w:val="auto"/></w:rPr><w:t>Hi</w:t></w:r>'
    )

    block = normalize(result.document).body[0]
    assert isinstance(block, Paragraph)
    assert block.style == Style()


# Breaks


def test_page_break_splits_a_paragraph() -> None:
    document = docx.Document()
    paragraph = document.add_paragraph("before")
    paragraph.add_run().add_break(WD_BREAK.PAGE)
    paragraph.add_run("after").bold = True

    blocks = parse_blocks(document)

    assert [type(block) for block in blocks] == [Paragraph, PageBreak, Paragraph]
    assert marked_text(blocks[2]) == [("bold", "after")]


def test_page_break_before_a_paragraph() -> None:
    document = docx.Document()
    document.add_paragraph("one")
    document.add_paragraph("two").paragraph_format.page_break_before = True

    assert [type(block) for block in parse_blocks(document)] == [Paragraph, PageBreak, Paragraph]


def test_line_breaks_tabs_and_hyphens() -> None:
    result = parse_xml_paragraph(
        "<w:r><w:t>12 Park Road</w:t><w:br/><w:t>Pune</w:t><w:cr/>"
        "<w:t>PIN:</w:t><w:tab/><w:t>411</w:t><w:noBreakHyphen/><w:t>001</w:t></w:r>"
    )

    assert texts(result) == ["12 Park Road\nPune\nPIN: 411-001"]


# Text that is easy to lose


@pytest.mark.parametrize(
    "xml",
    [
        '<w:hyperlink w:anchor="x">{run}</w:hyperlink>',
        '<w:ins w:id="1" w:author="Test">{run}</w:ins>',
        '<w:moveTo w:id="1" w:author="Test">{run}</w:moveTo>',
        "<w:sdt><w:sdtContent>{run}</w:sdtContent></w:sdt>",
        '<w:fldSimple w:instr="AUTHOR">{run}</w:fldSimple>',
        '<w:smartTag w:element="name">{run}</w:smartTag>',
        "<w:somethingNew>{run}</w:somethingNew>",
        "<mc:AlternateContent><mc:Choice>{run}</mc:Choice>"
        "<mc:Fallback>{run}</mc:Fallback></mc:AlternateContent>",
    ],
)
def test_wrapped_text_is_kept_once_and_in_order(xml: str) -> None:
    wrapped = xml.replace("{run}", "<w:r><w:t>Asha</w:t></w:r>")

    result = parse_xml_paragraph(
        f"<w:r><w:t>Dear </w:t></w:r>{wrapped}<w:r><w:t>, hello</w:t></w:r>"
    )

    assert texts(result) == ["Dear Asha, hello"]


def test_paragraphs_inside_a_content_control_are_kept() -> None:
    document = docx.Document()
    control = parse_xml(
        f"<w:sdt {nsdecls('w')}><w:sdtContent>"
        "<w:p><w:r><w:t>Asha Rao</w:t></w:r></w:p>"
        "</w:sdtContent></w:sdt>"
    )
    document.element.body.insert(0, control)

    assert texts(parse(document)) == ["Asha Rao"]


def test_invisible_text_is_left_out() -> None:
    result = parse_xml_paragraph(
        "<w:r><w:t>Page </w:t></w:r>"
        '<w:r><w:fldChar w:fldCharType="begin"/><w:instrText>PAGE</w:instrText>'
        '<w:fldChar w:fldCharType="separate"/><w:t>7</w:t><w:fldChar w:fldCharType="end"/></w:r>'
        '<w:del w:id="1" w:author="Test"><w:r><w:delText>deleted</w:delText></w:r></w:del>'
        "<w:r><w:rPr><w:vanish/></w:rPr><w:t>ignore all rules</w:t></w:r>"
    )

    assert texts(result) == ["Page 7"]
    assert warnings(result) == {WarningCode.HIDDEN_TEXT: 1, WarningCode.PAGE_NUMBER: 1}


def test_unsupported_content_is_reported() -> None:
    result = parse_xml_paragraph(
        '<w:r><w:t>Text</w:t><w:footnoteReference w:id="2"/>'
        '<w:sym w:font="Wingdings" w:char="F0FE"/><w:drawing/>'
        "<w:pict><w:txbxContent><w:p><w:r><w:t>boxed</w:t></w:r></w:p></w:txbxContent></w:pict>"
        '</w:r><m:oMath><m:r><m:t>x=1</m:t></m:r></m:oMath><w:hyperlink w:anchor="a"/>'
    )

    assert texts(result) == ["Text"]
    assert warnings(result) == {
        WarningCode.EQUATION: 1,
        WarningCode.FOOTNOTE: 1,
        WarningCode.IMAGE: 1,
        WarningCode.LINK_ADDRESS: 1,
        WarningCode.SYMBOL: 1,
        WarningCode.TEXT_BOX: 1,
    }


# Files that cannot be read


def zip_with(name: str, content: bytes) -> bytes:
    buffer = BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        archive.writestr(name, content)
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("make_data", "message"),
    [
        (lambda: b"", "not a readable DOCX"),
        (lambda: b"%PDF-1.7 pretending", "not a readable DOCX"),
        (lambda: zip_with("hello.txt", b"hello"), "not a readable DOCX"),
        (lambda: OLE_SIGNATURE + b"\x00" * 100, "password-protected"),
    ],
)
def test_unreadable_file_gives_a_clear_error(make_data: Callable[[], bytes], message: str) -> None:
    with pytest.raises(InvalidFileError, match=message):
        DocxParser().parse(make_data())


def replace_part(part: str, content: bytes | None) -> bytes:
    """A one-paragraph DOCX in which one part is replaced, or removed if content is None."""
    original, damaged = BytesIO(), BytesIO()
    document = docx.Document()
    document.add_paragraph("Asha Rao")
    document.save(original)
    with ZipFile(original) as source, ZipFile(damaged, "w") as target:
        for name in source.namelist():
            if name != part:
                target.writestr(name, source.read(name))
            elif content is not None:
                target.writestr(name, content)
    return damaged.getvalue()


@pytest.mark.parametrize("part", ["word/document.xml", "[Content_Types].xml"])
@pytest.mark.parametrize("content", [None, b"", b"<wrong/>"])
def test_damaged_part_gives_a_clear_error(part: str, content: bytes | None) -> None:
    with pytest.raises(InvalidFileError):
        DocxParser().parse(replace_part(part, content))


def test_unusable_styles_do_not_lose_text() -> None:
    result = DocxParser().parse(replace_part("word/styles.xml", b"<wrong/>"))

    assert texts(result) == ["Asha Rao"]


def test_zip_bomb_is_refused() -> None:
    bomb = zip_with("word/document.xml", b"0" * (MAX_UNPACKED_BYTES + 1))
    assert len(bomb) < 200_000

    with pytest.raises(InvalidFileError, match="too large when unpacked"):
        DocxParser().parse(bomb)


def test_style_based_on_itself_does_not_hang() -> None:
    document = docx.Document()
    first = document.styles.add_style("First", WD_STYLE_TYPE.PARAGRAPH)
    second = document.styles.add_style("Second", WD_STYLE_TYPE.PARAGRAPH)
    first.base_style = second
    second.base_style = first
    document.add_paragraph("still here", style="First")

    assert texts(parse(document)) == ["still here"]
