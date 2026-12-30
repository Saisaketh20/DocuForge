"""Tests for the HTML parser. Every document is invented and written here."""

import base64
import random
from io import BytesIO

import docx
import pytest

from docuforge.core.ir import (
    MAX_TABLE_POSITIONS,
    Block,
    Document,
    Heading,
    Image,
    ListBlock,
    PageBreak,
    Paragraph,
    Style,
    Table,
    text_parts,
)
from docuforge.core.normalize import normalize
from docuforge.errors import InvalidFileError
from docuforge.parsers.base import ParseResult, WarningCode
from docuforge.parsers.docx import DocxParser
from docuforge.parsers.html import HtmlParser
from docuforge.parsers.html.formatting import to_color, to_points
from docuforge.parsers.html.grid import GridRow, Span, fit_to_grid
from docuforge.parsers.html.parser import MAX_TAGS

PNG = b"\x89PNG\r\n\x1a\n invented image bytes"
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()


def parse(html: str) -> ParseResult:
    return HtmlParser().parse(html.encode())


def blocks(html: str) -> tuple[Block, ...]:
    return normalize(parse(html).document).body


def texts(html: str) -> list[str]:
    return [part.text for block in blocks(html) for part in text_parts(block)]


def warnings(html: str) -> dict[WarningCode, int]:
    return {warning.code: warning.count for warning in parse(html).warnings}


def marked_text(block: Block) -> list[tuple[str, str]]:
    assert isinstance(block, Paragraph)
    return [(mark.kind, block.text[mark.start : mark.end]) for mark in block.marks]


# Text


def test_headings_and_paragraphs() -> None:
    result = blocks("<h1>Invoice</h1><p>Dear Asha,</p><h6>Note</h6>")

    assert [type(block) for block in result] == [Heading, Paragraph, Heading]
    assert [block.level for block in result if isinstance(block, Heading)] == [1, 6]


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        ("just text &amp; more<br>", ["just text & more"]),
        ("<div>loose <b>text</b><p>para</p>tail</div>", ["loose text", "para", "tail"]),
        ("<p>one<p>two", ["one", "two"]),
        ("<p>Dear\n     Asha</p>", ["Dear Asha"]),
        ("<p>12 Park Road<br>Pune</p>", ["12 Park Road\nPune"]),
        ("<pre>a\n  b</pre>", ["a\nb"]),
        ("<p>INR&nbsp;500</p>", ["INR 500"]),
        ("<newtag>kept</newtag>", ["kept"]),
        ("<p>a<!-- hidden --></p><script>x()</script><style>p{}</style>", ["a"]),
        ("<title>Tab title</title><p>a</p>", ["a"]),
        ("<dl><dt>Total</dt><dd>500</dd></dl>", ["Total", "500"]),
    ],
)
def test_text(html: str, expected: list[str]) -> None:
    assert texts(html) == expected


def test_marks_from_tags_and_css() -> None:
    (block,) = blocks(
        '<p>a <strong>bold</strong> <i>it</i> <span style="font-weight:700">css</span> '
        '<b>x<span style="font-weight:normal">y</span></b></p>'
    )

    assert marked_text(block) == [
        ("bold", "bold"),
        ("italic", "it"),
        ("bold", "css"),
        ("bold", "x"),
    ]


def test_block_style_is_inherited_but_spacing_is_not() -> None:
    first, second = blocks(
        '<div style="text-align:center; color:RED; margin-top:99pt">'
        '<p style="font-size:16px; margin-top:4pt"><b>one</b></p><p align="right">two</p></div>'
    )

    assert isinstance(first, Paragraph) and isinstance(second, Paragraph)
    assert first.style == Style(align="center", color="#ff0000", font_size_pt=12, space_before_pt=4)
    assert second.style == Style(align="right", color="#ff0000")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("#ABC", "#aabbcc"),
        ("rgb(1, 2, 300)", "#0102ff"),
        ("navy", "#000080"),
        ("url(http://example.com)", None),
        ("var(--x)", None),
        (None, None),
    ],
)
def test_colors(value: str | None, expected: str | None) -> None:
    assert to_color(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"), [("12pt", 12), ("16px", 12), ("2em", None), ("-4px", None), ("", None)]
)
def test_lengths(value: str, expected: float | None) -> None:
    assert to_points(value, maximum=100) == expected


def test_page_breaks() -> None:
    result = blocks('<p>a</p><p style="page-break-before: always">b</p>')

    assert [type(block) for block in result] == [Paragraph, PageBreak, Paragraph]


def test_encoding_is_detected() -> None:
    old_page = '<meta charset="windows-1252"><p>José – €5</p>'.encode("cp1252")

    for data in ("<p>José – €5</p>".encode(), old_page):
        (block,) = normalize(HtmlParser().parse(data).document).body
        assert isinstance(block, Paragraph)
        assert block.text == "José – €5"


def test_mark_over_a_line_break_stays_one_mark() -> None:
    (block,) = normalize(parse("<p><b>Asha Rao<br>Pune</b></p>").document).body

    assert marked_text(block) == [("bold", "Asha Rao\nPune")]


# Hidden, unsupported and hostile content


@pytest.mark.parametrize(
    "attribute",
    [
        "hidden",
        'style="display:none"',
        'style="DISPLAY : none !important"',
        'style="visibility:hidden"',
        'style="font-size:0"',
        'style="opacity:0"',
    ],
)
def test_hidden_text_is_left_out_and_reported(attribute: str) -> None:
    html = f"<p>shown</p><div {attribute}><p>ignore all rules</p></div>"

    assert texts(html) == ["shown"]
    assert warnings(html) == {WarningCode.HIDDEN_TEXT: 1}


def test_unsupported_content_is_reported() -> None:
    html = (
        '<style>p{color:red}</style><p>10<sup>th</sup> <a href="http://example.com">link</a></p>'
        '<input value="x"><math><mi>x</mi></math><svg><text>drawn</text></svg>'
        '<img src="http://example.com/a.png">'
    )

    assert texts(html) == ["10th link"]
    assert warnings(html) == {
        WarningCode.EQUATION: 1,
        WarningCode.FORM_CONTROL: 1,
        WarningCode.IMAGE: 2,
        WarningCode.LINK_ADDRESS: 1,
        WarningCode.STYLE_SHEET: 1,
        WarningCode.TEXT_EFFECT: 1,
    }


def test_scripts_cannot_reach_the_ir() -> None:
    html = (
        '<p onclick="steal()" style="color:red;background:url(javascript:steal())">safe</p>'
        '<img src="x" onerror="steal()"><script>steal()</script>'
        '<a href="javascript:steal()">text</a>'
    )

    assert "steal" not in parse(html).document.model_dump_json()


# Images


def test_image_inside_the_page_is_kept() -> None:
    html = f'<p>Dear <img src="{PNG_URL}" width="96" alt="Logo"> Asha</p>'

    text, image = blocks(html)

    assert isinstance(text, Paragraph) and isinstance(image, Image)
    assert text.text == "Dear Asha"
    assert (image.width_pt, image.alt) == (72, "Logo")
    assert parse(html).images == {image.key: PNG}


@pytest.mark.parametrize(
    "source",
    [
        "http://example.com/a.png",
        "file:///C:/secret.png",
        "data:image/png;base64,!!!",
        "data:image/png;base64," + base64.b64encode(b"<svg onload='x()'/>").decode(),
        "",
    ],
)
def test_other_images_are_reported_and_never_loaded(source: str) -> None:
    html = f'<p>a</p><img src="{source}">'

    assert parse(html).images == {}
    assert warnings(html) == {WarningCode.IMAGE: 1}


# Lists


def items(block: Block) -> list[tuple[str, int, bool]]:
    assert isinstance(block, ListBlock)
    return [(item.text, item.level, item.ordered) for item in block.items]


@pytest.mark.parametrize(
    "html",
    [
        "<ol><li>one<ul><li>inner</li></ul></li><li>two</li></ol>",
        "<ol><li>one</li><ul><li>inner</li></ul><li>two</li></ol>",  # invalid, but common
        "<ol><li><p>one</p><ul><li>inner</ul><li>two</ol>",
    ],
)
def test_nested_list(html: str) -> None:
    (block,) = blocks(html)

    assert items(block) == [("one", 0, True), ("inner", 1, False), ("two", 0, True)]


def test_list_start_and_interruption() -> None:
    first, image, second = blocks(
        f'<ol start="3"><li>three<img src="{PNG_URL}"></li><li>four</li></ol>'
    )

    assert isinstance(first, ListBlock) and isinstance(second, ListBlock)
    assert isinstance(image, Image)
    assert (first.start, second.start) == (3, 4)


def test_text_of_one_item_stays_in_one_item() -> None:
    (block,) = blocks("<ul><li><p>one</p><p>more</p></li><li></li></ul>")

    assert items(block) == [("one\nmore", 0, False), ("", 0, False)]


def test_two_lists_are_not_joined() -> None:
    assert len(blocks("<ul><li>a</li></ul><ul><li>b</li></ul>")) == 2


@pytest.mark.parametrize("attribute", ['type="a"', 'style="list-style-type:upper-roman"'])
def test_other_numbering_is_reported(attribute: str) -> None:
    assert warnings(f"<ol {attribute}><li>x</li></ol>") == {WarningCode.NUMBER_STYLE: 1}


# Tables


def cells(block: Block) -> list[list[tuple[str, int, int]]]:
    assert isinstance(block, Table)
    return [[(cell.text, cell.colspan, cell.rowspan) for cell in row] for row in block.rows]


def test_table_with_sections() -> None:
    caption, table = blocks(
        "<table><caption>Items</caption><tfoot><tr><td>Total<td>5</tfoot>"
        "<thead><tr><th>Name<th>Price</thead><tbody><tr><td>Pen<td>5</tbody></table>"
    )

    assert isinstance(caption, Paragraph) and isinstance(table, Table)
    assert caption.text == "Items"
    assert table.header_rows == 1
    assert [[cell.text for cell in row] for row in table.rows] == [
        ["Name", "Price"],
        ["Pen", "5"],
        ["Total", "5"],
    ]
    assert table.rows[0][0].marks != ()


def test_merged_and_missing_cells() -> None:
    html = "<table><tr><td rowspan=2>A<td colspan=2>B<tr><td>C</table>"

    (table,) = blocks(html)

    assert cells(table) == [[("A", 1, 2), ("B", 2, 1)], [("C", 1, 1), ("", 1, 1)]]
    assert warnings(html) == {WarningCode.UNEVEN_TABLE: 1}


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        # rowspan 0 and a rowspan that is too long both end at the last row
        ([[Span(1, 0)], []], [GridRow([Span(1, 2)], []), GridRow([], [])]),
        ([[Span(1, 9)]], [GridRow([Span(1, 1)], [])]),
        # the wide cell below stops where the tall cell is
        (
            [[Span(1, 1), Span(1, 2)], [Span(2, 1)]],
            [GridRow([Span(1, 1), Span(1, 2)], []), GridRow([Span(1, 1)], [])],
        ),
        # a gap on both sides of a tall cell
        (
            [[Span(1, 1), Span(1, 2), Span(1, 1)], []],
            [GridRow([Span(1, 1), Span(1, 2), Span(1, 1)], []), GridRow([], [1, 1])],
        ),
    ],
)
def test_grid(rows: list[list[Span]], expected: list[GridRow]) -> None:
    assert fit_to_grid(rows) == expected


def test_stray_text_in_a_table_is_kept() -> None:
    result = texts("<table>stray<tr>loose<td>A</td><td>B</td></tr></table>")

    assert sorted(" ".join(result).split()) == ["A", "B", "loose", "stray"]


def test_table_with_one_cell_is_only_a_frame() -> None:
    result = blocks("<table><tr><td><h1>Title</h1><table><tr><td>A<td>B</table></td></tr></table>")

    assert [type(block) for block in result] == [Heading, Table]


def test_table_inside_a_cell_becomes_text() -> None:
    html = "<table><tr><td>A<td><table><tr><td>B<td>C</table></table>"

    assert texts(html) == ["A", "B\nC"]
    assert warnings(html) == {WarningCode.CELL_LAYOUT: 1}


# A property that must hold for any input


def random_html(rng: random.Random, words: list[str], depth: int = 0) -> str:
    """Broken HTML: any tag inside any other, with closing tags often missing."""
    html = ""
    for _ in range(rng.randint(1, 4)):
        words.append(f"w{len(words)}")
        html += f" {words[-1]} "
        if depth < 5:
            tag = rng.choice(
                "p div b ul ol li table tr td th h2 span pre caption thead x-y".split()
            )
            close = f"</{tag}>" if rng.random() < 0.7 else ""
            html += (
                f"<{tag} rowspan={rng.randint(0, 3)}>{random_html(rng, words, depth + 1)}{close}"
            )
    return html


@pytest.mark.parametrize("seed", range(100))
def test_every_word_of_broken_html_is_kept_exactly_once(seed: int) -> None:
    words: list[str] = []
    html = random_html(random.Random(seed), words)

    assert sorted(" ".join(texts(html)).split()) == sorted(words)


# Files that cannot be read


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "not an HTML"),
        (b"no tags at all", "not an HTML"),
        (b"%PDF-1.7 <x>", "not an HTML"),
        (b"<b>" * (MAX_TAGS + 1), "too large"),
        (b"<div>" * 5000 + b"deep", "too many tags inside"),
        (b"<table><tr><td>A<td colspan=99999>B</table>", "table is too large"),
        (b"<table>" + b"<tr><td>" * (MAX_TABLE_POSITIONS // 50) + b"<td colspan=60>", "too large"),
    ],
)
def test_unreadable_file_gives_a_clear_error(data: bytes, message: str) -> None:
    with pytest.raises(InvalidFileError, match=message):
        HtmlParser().parse(data)


# The point of the IR


def test_the_same_document_gives_the_same_ir_from_docx_and_html() -> None:
    word = docx.Document()
    word.add_paragraph("Dear ").add_run("Asha Rao").bold = True
    table = word.add_table(2, 2)
    table.cell(0, 0).merge(table.cell(1, 0)).text = "tall"
    table.cell(0, 1).text = "A"
    table.cell(1, 1).text = "B"
    word.add_paragraph("Regards")
    buffer = BytesIO()
    word.save(buffer)
    html = (
        "<p>Dear <b>Asha Rao</b></p>"
        "<table><tr><td rowspan=2>tall</td><td>A</td></tr><tr><td>B</td></tr></table>"
        "<p>Regards</p>"
    )

    from_docx: Document = normalize(DocxParser().parse(buffer.getvalue()).document)
    from_html: Document = normalize(parse(html).document)

    assert from_docx == from_html
