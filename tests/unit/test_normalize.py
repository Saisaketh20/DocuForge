"""Tests for the normalizer: clean text, moved marks, final ids."""

import random

import pytest

from docuforge.core.ir import (
    Document,
    Heading,
    Image,
    ListBlock,
    ListItem,
    Mark,
    PageBreak,
    PageNumber,
    Paragraph,
    Style,
    Table,
    TableCell,
    ValueField,
    text_parts,
)
from docuforge.core.normalize import clean_text, normalize


def normalize_paragraph(text: str, *marks: Mark) -> Paragraph:
    document = normalize(Document(body=(Paragraph(id="b1", text=text, marks=marks),)))
    block = document.body[0]
    assert isinstance(block, Paragraph)
    return block


def marked_text(block: Paragraph) -> list[tuple[str, str]]:
    return [(mark.kind, block.text[mark.start : mark.end]) for mark in block.marks]


# Text


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Dear   Asha", "Dear Asha"),
        ("  Dear Asha  ", "Dear Asha"),
        ("Total:\tINR\u00a012,500", "Total: INR 12,500"),
        ("12 Park Road  \n  Pune", "12 Park Road\nPune"),
        ("12 Park Road\r\nPune", "12 Park Road\nPune"),
        ("one\n\ntwo", "one\n\ntwo"),
        ("\n \n one \n \n", "one"),
        ("zero\u200bwidth\ufeff so\u00adft", "zerowidth soft"),
        ("nul\x00 char", "nul char"),
        ("a \u200b b", "a b"),
        (" \t\u00a0\n", ""),
        ("", ""),
    ],
)
def test_text_is_cleaned(raw: str, clean: str) -> None:
    assert clean_text(raw)[0] == clean


@pytest.mark.parametrize("text", ["क्\u200dष", "👩\u200d💻", "می\u200cخواهم", "José ₹500 — “ok”"])
def test_meaningful_characters_are_kept(text: str) -> None:
    assert clean_text(text)[0] == text


# Marks


def test_mark_moves_with_its_text() -> None:
    block = normalize_paragraph("  Dear   Asha", Mark(start=9, end=13, kind="bold"))

    assert marked_text(block) == [("bold", "Asha")]


def test_mark_shrinks_when_its_edges_are_removed() -> None:
    block = normalize_paragraph("  Asha  ", Mark(start=0, end=8, kind="bold"))

    assert marked_text(block) == [("bold", "Asha")]


def test_mark_on_removed_text_disappears() -> None:
    block = normalize_paragraph("Asha   ", Mark(start=5, end=7, kind="bold"))

    assert block.marks == ()


def test_split_marks_are_merged() -> None:
    block = normalize_paragraph(
        "Asha Rao",
        Mark(start=4, end=8, kind="bold"),
        Mark(start=0, end=2, kind="bold"),
        Mark(start=2, end=4, kind="bold"),
        Mark(start=2, end=4, kind="italic"),
    )

    assert marked_text(block) == [("bold", "Asha Rao"), ("italic", "ha")]


def test_separate_marks_are_not_merged() -> None:
    block = normalize_paragraph(
        "one two", Mark(start=0, end=3, kind="bold"), Mark(start=4, end=7, kind="bold")
    )

    assert marked_text(block) == [("bold", "one"), ("bold", "two")]


def test_page_number_moves_with_its_text() -> None:
    number = PageNumber(start=8, end=10, kind="current")
    raw = Paragraph(id="b1", text="  Page  12 ", page_numbers=(number,))

    (block,) = normalize(Document(body=(raw,))).body

    assert isinstance(block, Paragraph)
    assert block.text == "Page 12"
    assert block.page_numbers == (PageNumber(start=5, end=7, kind="current"),)


# Blocks and ids


def messy_document() -> Document:
    return Document(
        header=(Paragraph(id="x9", text=" Example  Traders "),),
        body=(
            Paragraph(id="x1", text="   "),
            Heading(id="x2", text="Terms ", level=2, style=Style(align="center")),
            ListBlock(
                id="x3",
                start=3,
                items=(
                    ListItem(id="x4", text="First", ordered=True),
                    ListItem(id="x5", text=" ", ordered=True),
                    ListItem(id="x6", text="Third ", ordered=True, level=1),
                ),
            ),
            Table(
                id="x7",
                rows=(
                    (TableCell(id="x8", text=" A ", colspan=2),),
                    (TableCell(id="x10", text=""), TableCell(id="x11", text="B")),
                ),
            ),
            Image(id="x12", key="logo.png", alt=" Logo "),
            PageBreak(id="x13"),
        ),
        footer=(Paragraph(id="x14", text="Page 1"),),
    )


def test_ids_are_assigned_and_only_empty_paragraphs_are_dropped() -> None:
    document = normalize(messy_document())

    assert [block.id for block in document.blocks()] == ["b1", "b2", "b3", "b4", "b5", "b6", "b7"]
    assert [(p.id, p.text) for block in document.blocks() for p in text_parts(block)] == [
        ("b1", "Example Traders"),
        ("b2", "Terms"),
        ("b3.i1", "First"),
        ("b3.i2", ""),
        ("b3.i3", "Third"),
        ("b4.r1.c1", "A"),
        ("b4.r2.c1", ""),
        ("b4.r2.c2", "B"),
        ("b7", "Page 1"),
    ]


def test_everything_else_is_kept() -> None:
    _, heading, list_block, table, image, page_break, _ = normalize(messy_document()).blocks()

    assert heading == Heading(id="b2", text="Terms", level=2, style=Style(align="center"))
    assert isinstance(list_block, ListBlock)
    assert list_block.start == 3
    assert [(item.level, item.ordered) for item in list_block.items] == [
        (0, True),
        (0, True),
        (1, True),
    ]
    assert isinstance(table, Table)
    assert table.rows[0][0].colspan == 2
    assert image == Image(id="b5", key="logo.png", alt="Logo")
    assert page_break == PageBreak(id="b6")


def test_documents_with_fields_are_refused() -> None:
    with pytest.raises(ValueError, match="before fields"):
        normalize(Document(fields=(ValueField(name="total", type="currency"),)))


# Properties that must hold for any input


def test_normalizing_twice_changes_nothing() -> None:
    once = normalize(messy_document())

    assert normalize(once) == once


def test_random_text_keeps_every_visible_character_under_the_same_marks() -> None:
    rng = random.Random(1)  # fixed seed, so a failure can be repeated

    def visible(text: str) -> str:
        return "".join(char for char in text if char in "abé😀")

    for _ in range(3000):
        raw = "".join(rng.choices("abé😀 \t\n\r\u00a0\u200b\x00", k=rng.randint(1, 20)))
        start = rng.randrange(len(raw))
        end = rng.randint(start + 1, len(raw))

        clean, positions = clean_text(raw)

        assert visible(clean) == visible(raw)
        assert visible(clean[positions[start] : positions[end]]) == visible(raw[start:end])
        assert clean_text(clean)[0] == clean
        assert len(positions) == len(raw) + 1
