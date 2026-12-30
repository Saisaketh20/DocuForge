"""Tests for page numbers in DOCX files. Every document is invented and built here."""

from io import BytesIO

import docx
import pytest
from docx.document import Document as DocxDocument
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from docuforge.core.ir import Document, text_parts
from docuforge.core.normalize import normalize
from docuforge.parsers.base import WarningCode
from docuforge.parsers.docx import DocxParser

BEGIN = '<w:fldChar w:fldCharType="begin"/>'
SEPARATE = '<w:fldChar w:fldCharType="separate"/>'
END = '<w:fldChar w:fldCharType="end"/>'


def code(text: str) -> str:
    return f'<w:instrText xml:space="preserve">{text}</w:instrText>'


def run(inner_xml: str) -> str:
    return f"<w:r>{inner_xml}</w:r>"


def text(value: str) -> str:
    return run(f'<w:t xml:space="preserve">{value}</w:t>')


def field(name: str, result: str) -> str:
    return run(BEGIN) + run(code(name)) + run(SEPARATE) + result + run(END)


def with_paragraph(inner_xml: str) -> DocxDocument:
    document = docx.Document()
    document.element.body.insert(0, parse_xml(f"<w:p {nsdecls('w')}>{inner_xml}</w:p>"))
    return document


def read(document: DocxDocument) -> tuple[Document, dict[WarningCode, int]]:
    buffer = BytesIO()
    document.save(buffer)
    result = DocxParser().parse(buffer.getvalue())
    return normalize(result.document), {w.code: w.count for w in result.warnings}


def numbers(document: Document) -> list[tuple[str, str]]:
    """Each page number with the text it covers."""
    return [
        (number.kind, part.text[number.start : number.end])
        for block in document.blocks()
        for part in text_parts(block)
        for number in part.page_numbers
    ]


def all_text(document: Document) -> str:
    return "|".join(part.text for block in document.blocks() for part in text_parts(block))


@pytest.mark.parametrize(
    "xml",
    [
        text("Page ") + field(" PAGE ", text("4")) + text(" of ") + field("NUMPAGES", text("12")),
        text("Page ")
        + f'<w:fldSimple w:instr=" page \\* MERGEFORMAT ">{text("4")}</w:fldSimple>'
        + text(" of ")
        + f'<w:fldSimple w:instr="NUMPAGES">{text("12")}</w:fldSimple>',
        text("Page ")
        + run(BEGIN + code("PA") + code("GE") + SEPARATE + "<w:t>4</w:t>" + END)
        + text(" of ")
        + field("NUMPAGES", text("1") + text("2")),
    ],
    ids=["long form", "short form", "split over runs"],
)
def test_page_numbers_are_marked_and_the_text_is_unchanged(xml: str) -> None:
    document, warnings = read(with_paragraph(xml))

    assert all_text(document) == "Page 4 of 12"
    assert numbers(document) == [("current", "4"), ("total", "12")]
    assert warnings == {}


@pytest.mark.parametrize(
    "xml",
    [
        field("PAGE", ""),
        run(BEGIN + code("PAGE") + END),
        '<w:fldSimple w:instr="PAGE"/>',
    ],
)
def test_missing_result_becomes_1(xml: str) -> None:
    document, warnings = read(with_paragraph(text("Page ") + xml + text(".")))

    assert all_text(document) == "Page 1."
    assert numbers(document) == [("current", "1")]
    assert warnings == {}


def test_other_fields_stay_normal_text() -> None:
    document, warnings = read(with_paragraph(field("DATE", text("5 January 2027"))))

    assert all_text(document) == "5 January 2027"
    assert numbers(document) == []
    assert warnings == {}


def test_calculated_page_number_is_fixed_text_and_reported() -> None:
    inner = run(BEGIN) + run(code("PAGE")) + run(SEPARATE) + text("4") + run(END)
    calculation = (
        run(BEGIN) + run(code("= ")) + inner + run(code(" - 1")) + run(SEPARATE) + text("3")
    )

    document, warnings = read(with_paragraph(text("Page ") + calculation + run(END)))

    assert all_text(document) == "Page 3"  # not "Page 43": Word never shows the inner 4
    assert numbers(document) == []
    assert warnings == {WarningCode.PAGE_NUMBER: 1, WarningCode.HIDDEN_TEXT: 1}


def test_page_number_inside_a_page_number_is_kept_once() -> None:
    document, warnings = read(with_paragraph(field("PAGE", field("PAGE", text("4")))))

    assert all_text(document) == "4"
    assert numbers(document) == [("current", "4")]
    assert warnings == {WarningCode.PAGE_NUMBER: 1}


@pytest.mark.parametrize("name", ["PAGEREF _Toc1 \\h", "SECTIONPAGES"])
def test_unsupported_page_numbers_are_reported(name: str) -> None:
    document, warnings = read(with_paragraph(field(name, text("7"))))

    assert all_text(document) == "7"
    assert numbers(document) == []
    assert warnings == {WarningCode.PAGE_NUMBER: 1}


def test_roman_number_is_marked_and_reported() -> None:
    document, warnings = read(with_paragraph(field("PAGE \\* roman", text("iv"))))

    assert numbers(document) == [("current", "iv")]
    assert warnings == {WarningCode.NUMBER_STYLE: 1}


def test_hidden_and_deleted_page_numbers_are_not_imported() -> None:
    hidden = "<w:r><w:rPr><w:vanish/></w:rPr><w:t>4</w:t></w:r>"
    deleted = f'<w:del w:id="1" w:author="Test">{field("PAGE", "")}</w:del>'

    document, warnings = read(with_paragraph(text("Total") + field("PAGE", hidden) + deleted))

    assert all_text(document) == "Total"
    assert numbers(document) == []
    assert warnings == {WarningCode.HIDDEN_TEXT: 1}


def test_field_over_several_paragraphs_keeps_its_text() -> None:
    document = docx.Document()
    for inner_xml in (
        run(BEGIN) + run(code("TOC")) + run(SEPARATE) + text("Terms"),
        text("Salary") + run(END),
        text("Dear Asha Rao,"),
    ):
        paragraph = parse_xml(f"<w:p {nsdecls('w')}>{inner_xml}</w:p>")
        document.element.body.insert(len(document.element.body) - 1, paragraph)

    assert all_text(read(document)[0]) == "Terms|Salary|Dear Asha Rao,"


def test_page_number_in_a_footer_table() -> None:
    document = docx.Document()
    footer = document.sections[0].footer
    cell = footer.add_table(rows=1, cols=2, width=document.sections[0].page_width).cell(0, 1)
    cell.text = "Example Traders"
    page = text("Page ") + field("PAGE", text("2"))
    cell._tc.append(parse_xml(f"<w:p {nsdecls('w')}>{page}</w:p>"))

    result, _ = read(document)

    assert all_text(result) == "|Example Traders\nPage 2"
    assert numbers(result) == [("current", "2")]


@pytest.mark.parametrize(
    ("setting", "expected"),
    [
        ('w:start="1"', {}),
        ('w:start="5"', {WarningCode.PAGE_NUMBER: 1}),
        ('w:fmt="lowerRoman"', {WarningCode.PAGE_NUMBER: 1}),
    ],
)
def test_unusual_counting_is_reported(setting: str, expected: dict[WarningCode, int]) -> None:
    document = with_paragraph(field("PAGE", text("5")))
    section = document.sections[0]._sectPr
    section.append(parse_xml(f"<w:pgNumType {nsdecls('w')} {setting}/>"))

    assert read(document)[1] == expected
