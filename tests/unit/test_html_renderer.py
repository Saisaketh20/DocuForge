"""Tests for the HTML renderer. All content is invented."""

import re

import pytest
from bs4 import BeautifulSoup
from random_ir import PNG, PNG_KEY, RandomDocument

from docuforge.core.ir import (
    Block,
    Document,
    Heading,
    Image,
    ListBlock,
    ListItem,
    Mark,
    PageNumber,
    Paragraph,
    Style,
    Table,
    TableCell,
)
from docuforge.core.normalize import normalize
from docuforge.errors import RenderError
from docuforge.parsers.html import HtmlParser
from docuforge.renderers.common import number_items, split_text
from docuforge.renderers.html import HtmlRenderer


def render(*blocks: Block) -> str:
    return HtmlRenderer().render(Document(body=blocks), {}).decode("utf-8")


def body_of(page: str) -> str:
    """What is inside <main>, without the line breaks between tags."""
    match = re.search(r"<main>\n(.*)</main>", page, re.DOTALL)
    assert match
    return match[1].replace("\n", "")


# Nothing is lost


@pytest.mark.parametrize("first_seed", range(0, 200, 100))
def test_random_documents_come_back_unchanged(first_seed: int) -> None:
    for seed in range(first_seed, first_seed + 100):
        document = RandomDocument(seed).build()

        page = HtmlRenderer().render(document, {PNG_KEY: PNG})
        result = HtmlParser().parse(page)

        # HTML has no separate header and footer, so our parser puts them in the body.
        assert normalize(result.document).body == tuple(document.blocks()), f"seed {seed}"


# Text from a document is never code


@pytest.mark.parametrize(
    "text",
    [
        "<script>alert(1)</script>",
        "</p></main><img src=x onerror=alert(1)>",
        "{{ 7 * 7 }} {% for x in y %}",
        "{{ document.__class__.__mro__ }}",
        "&lt;b&gt; &amp; \"quotes\" 'too'",
    ],
)
def test_text_is_shown_and_never_run(text: str) -> None:
    logo = Image(id="b2", key=PNG_KEY, alt=text)
    document = Document(body=(Heading(id="b1", text=text, level=1), logo))

    page = BeautifulSoup(HtmlRenderer().render(document, {PNG_KEY: PNG}), "lxml")

    assert page.h1 is not None and page.h1.get_text() == text
    assert page.title is not None and page.title.get_text() == text
    assert [image["alt"] for image in page.find_all("img")] == [text]
    assert page.find("script") is None


def test_page_allows_no_scripts_and_no_network() -> None:
    page = render(Paragraph(id="b1", text="Hello"))

    assert "default-src 'none'; img-src data:; style-src 'unsafe-inline'" in page
    assert not re.search(r"https?://|<script|<link|@import|url\(", page)


# Text pieces


def test_overlapping_marks_become_separate_pieces() -> None:
    part = Paragraph(
        id="b1",
        text="one TWO three",
        marks=(Mark(start=0, end=7, kind="bold"), Mark(start=4, end=13, kind="italic")),
    )

    assert [(piece.text, set(piece.kinds)) for piece in split_text(part)] == [
        ("one ", {"bold"}),
        ("TWO", {"bold", "italic"}),
        (" three", {"italic"}),
    ]
    assert body_of(render(part)) == (
        "<p><strong>one </strong><strong><em>TWO</em></strong><em> three</em></p>"
    )


def test_page_numbers_can_be_found_by_their_class() -> None:
    part = Paragraph(
        id="b1",
        text="Page 1 of 3",
        marks=(Mark(start=0, end=11, kind="bold"),),
        page_numbers=(
            PageNumber(start=5, end=6, kind="current"),
            PageNumber(start=10, end=11, kind="total"),
        ),
    )

    page = BeautifulSoup(render(part), "lxml")

    assert page.p is not None and page.p.get_text() == "Page 1 of 3"
    assert [span.get_text() for span in page.select(".page-current, .page-total")] == ["1", "3"]


# Lists


def make_list(*items: tuple[int, bool], start: int = 1) -> ListBlock:
    return ListBlock(
        id="b1",
        start=start,
        items=tuple(
            ListItem(id=f"b1.i{n}", text=f"t{n}", level=level, ordered=ordered)
            for n, (level, ordered) in enumerate(items, start=1)
        ),
    )


def test_items_are_numbered_as_in_word() -> None:
    block = make_list((0, True), (1, True), (1, True), (0, True), (1, True), (1, False), start=4)

    assert [number for _, number in number_items(block)] == [4, 1, 2, 5, 1, None]


def test_sub_list_is_inside_the_item_above_it() -> None:
    page = body_of(render(make_list((0, True), (1, False), (0, True), start=3)))

    assert page == '<ol start="3"><li>t1<ul><li>t2</li></ul></li><li>t3</li></ol>'


def test_sub_list_does_not_inherit_the_style_of_its_parent() -> None:
    red = ListItem(id="b1.i1", text="red", style=Style(color="#ff0000"))
    plain = ListItem(id="b1.i2", text="plain", level=1)

    page = body_of(render(ListBlock(id="b1", items=(red, plain))))

    assert page == '<ul><li><div style="color: #ff0000">red</div><ul><li>plain</li></ul></li></ul>'


def test_skipped_level_is_indented() -> None:
    page = body_of(render(make_list((0, False), (2, False), (1, False))))

    assert page == (
        '<ul><li>t1<ul style="margin-left: 24pt"><li>t2</li></ul><ul><li>t3</li></ul></li></ul>'
    )


def test_numbers_continue_after_a_bullet_on_the_same_level() -> None:
    page = body_of(render(make_list((0, True), (0, False), (0, True))))

    assert page == '<ol><li>t1</li></ol><ul><li>t2</li></ul><ol start="2"><li>t3</li></ol>'


# Tables and images


def test_header_cell_that_reaches_into_the_body_keeps_its_height() -> None:
    # A browser cuts a cell off at the end of <thead>, so here <thead> cannot be used.
    table = Table(
        id="b1",
        header_rows=1,
        rows=(
            (TableCell(id="b1.r1.c1", text="A", rowspan=2), TableCell(id="b1.r1.c2", text="B")),
            (TableCell(id="b1.r2.c1", text="C"),),
        ),
    )

    page = render(table)

    assert "<thead>" not in page
    assert '<th rowspan="2"' in page


@pytest.mark.parametrize("images", [{}, {"other.png": PNG}])
def test_missing_image_is_an_error(images: dict[str, bytes]) -> None:
    document = Document(body=(Image(id="b1", key=PNG_KEY),))

    with pytest.raises(RenderError, match="b1"):
        HtmlRenderer().render(document, images)
