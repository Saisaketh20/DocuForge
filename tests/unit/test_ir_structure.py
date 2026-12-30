"""Tests for the structure part of the IR: lists, tables, images, fields and documents."""

from typing import Any

import pytest
from pydantic import ValidationError

from docuforge.core.ir import (
    MAX_TABLE_COLUMNS,
    Document,
    Heading,
    Image,
    ListBlock,
    ListField,
    ListItem,
    PageBreak,
    Paragraph,
    Placeholder,
    Repeat,
    Table,
    TableCell,
    ValueField,
    text_parts,
)

INVOICES = ListField(
    name="invoices",
    fields=(
        ValueField(name="invoice_number", type="text", sample="INV-1"),
        ValueField(name="invoice_total", type="currency", sample="INR 500"),
    ),
)


def cell(cell_id: str, text: str = "", field: str | None = None, **spans: int) -> TableCell:
    """A cell. If `field` is given, a placeholder covers the whole text."""
    placeholders = (Placeholder(start=0, end=len(text), field=field),) if field else ()
    return TableCell(id=cell_id, text=text, placeholders=placeholders, **spans)


def invoice_table() -> Table:
    return Table(
        id="b3",
        header_rows=1,
        rows=(
            (cell("b3.r1.c1", "Number"), cell("b3.r1.c2", "Total")),
            (
                cell("b3.r2.c1", "INV-1", "invoice_number"),
                cell("b3.r2.c2", "INR 500", "invoice_total"),
            ),
        ),
        repeat=Repeat(field="invoices", row=1),
    )


def full_document() -> Document:
    """One document that uses every block type."""
    return Document(
        header=(Paragraph(id="b1", text="Example Traders"),),
        body=(
            Heading(id="b2", text="Invoices", level=1),
            invoice_table(),
            ListBlock(
                id="b4",
                start=3,
                items=(
                    ListItem(id="b4.i1", text="Pay by bank transfer", ordered=True),
                    ListItem(id="b4.i2", text="Quote the number", level=1),
                ),
            ),
            Image(id="b5", key="images/logo.png", width_pt=120, alt="Logo"),
            PageBreak(id="b6"),
        ),
        footer=(Paragraph(id="b7", text="Thank you"),),
        fields=(INVOICES,),
    )


# Whole document


def test_json_round_trip_keeps_every_block_type() -> None:
    document = full_document()

    loaded = Document.model_validate_json(document.model_dump_json())

    assert loaded == document
    assert [type(block) for block in loaded.blocks()] == [
        Paragraph,
        Heading,
        Table,
        ListBlock,
        Image,
        PageBreak,
        Paragraph,
    ]


def test_text_parts_finds_all_text_in_reading_order() -> None:
    texts = [part.text for block in full_document().blocks() for part in text_parts(block)]

    assert texts == [
        "Example Traders",
        "Invoices",
        "Number",
        "Total",
        "INV-1",
        "INR 500",
        "Pay by bank transfer",
        "Quote the number",
        "Thank you",
    ]


def test_empty_document_is_valid() -> None:
    assert list(Document().blocks()) == []


@pytest.mark.parametrize(
    "data",
    [
        {"ir_version": 2},
        {"body": [{"id": "b1", "type": "script", "text": "alert(1)"}]},
        {"body": [{"id": "b1", "text": "no type"}]},
    ],
)
def test_unknown_version_or_block_type_is_rejected(data: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Document.model_validate(data)


def test_duplicate_ids_are_rejected_across_sections() -> None:
    with pytest.raises(ValidationError, match="b1 is used twice"):
        Document(
            header=(Paragraph(id="b1", text="Header"),),
            body=(Paragraph(id="b1", text="Body"),),
        )


def test_duplicate_ids_are_rejected_inside_a_table() -> None:
    table = Table(id="b1", rows=((cell("b1.r1.c1"), cell("b1.r1.c1")),))

    with pytest.raises(ValidationError, match="used twice"):
        Document(body=(table,))


def test_document_errors_do_not_contain_document_text() -> None:
    data = {"body": [{"id": "b1", "type": "heading", "text": "Secret", "level": 9}]}

    with pytest.raises(ValidationError) as caught:
        Document.model_validate(data)

    assert "Secret" not in str(caught.value)


# Lists and images


def test_list_needs_at_least_one_item() -> None:
    with pytest.raises(ValidationError):
        ListBlock(id="b1", items=())


@pytest.mark.parametrize("key", ["../secret.png", "images/../../x.png", "/etc/x.png", "C:\\x.png"])
def test_image_key_cannot_leave_its_folder(key: str) -> None:
    with pytest.raises(ValidationError):
        Image(id="b1", key=key)


# Tables


def test_merged_cells_that_fill_a_rectangle_are_valid() -> None:
    # A A B
    # C D B
    Table(
        id="b1",
        rows=(
            (cell("b1.r1.c1", "A", colspan=2), cell("b1.r1.c2", "B", rowspan=2)),
            (cell("b1.r2.c1", "C"), cell("b1.r2.c2", "D")),
        ),
    )


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (((cell("b1.r1.c1"), cell("b1.r1.c2")), (cell("b1.r2.c1"),)), "same width"),
        (((),), "same width"),
        (((cell("b1.r1.c1", rowspan=2),),), "below the last row"),
        (((cell("b1.r1.c1", colspan=10**9),),), f"more than {MAX_TABLE_COLUMNS} columns"),
        (
            (
                (cell("b1.r1.c1"), cell("b1.r1.c2", rowspan=2)),
                (cell("b1.r2.c1", colspan=2),),
            ),
            "overlaps",
        ),
    ],
)
def test_broken_grid_is_rejected(rows: tuple[tuple[TableCell, ...], ...], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        Table(id="b1", rows=rows)


def test_header_rows_cannot_exceed_the_table() -> None:
    with pytest.raises(ValidationError, match="header_rows"):
        Table(id="b1", rows=((cell("b1.r1.c1"),),), header_rows=2)


def test_repeat_row_must_exist() -> None:
    with pytest.raises(ValidationError, match="does not exist"):
        Table(id="b1", rows=((cell("b1.r1.c1"),),), repeat=Repeat(field="invoices", row=1))


@pytest.mark.parametrize("row", [0, 1])
def test_repeat_row_cannot_be_part_of_a_vertical_merge(row: int) -> None:
    rows = (
        (cell("b1.r1.c1", rowspan=2), cell("b1.r1.c2")),
        (cell("b1.r2.c1"),),
        (cell("b1.r3.c1"), cell("b1.r3.c2")),
    )

    with pytest.raises(ValidationError, match="vertical merge"):
        Table(id="b1", rows=rows, repeat=Repeat(field="invoices", row=row))

    Table(id="b1", rows=rows, repeat=Repeat(field="invoices", row=2))


# Fields


def test_placeholder_must_name_a_defined_field() -> None:
    block = Paragraph(
        id="b1", text="Asha Rao", placeholders=(Placeholder(start=0, end=8, field="name"),)
    )

    with pytest.raises(ValidationError, match="cannot use field name"):
        Document(body=(block,))

    Document(body=(block,), fields=(ValueField(name="name", type="text"),))


@pytest.mark.parametrize("field", ["invoice_number", "invoices"])
def test_list_field_and_its_inner_fields_cannot_be_used_outside_the_row(field: str) -> None:
    block = Paragraph(
        id="b1", text="INV-1", placeholders=(Placeholder(start=0, end=5, field=field),)
    )

    with pytest.raises(ValidationError, match="cannot use field"):
        Document(body=(block,), fields=(INVOICES,))


def test_repeat_must_name_a_list_field() -> None:
    with pytest.raises(ValidationError, match="unknown list field"):
        Document(body=(invoice_table(),), fields=(ValueField(name="invoices", type="text"),))


def test_inner_field_names_must_be_unique_in_the_document() -> None:
    with pytest.raises(ValidationError, match="invoice_total is defined twice"):
        Document(fields=(INVOICES, ValueField(name="invoice_total", type="currency")))
