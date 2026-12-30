"""The Document IR: one typed description of a document, whatever format it came from.

Text is stored plain. Formatting and fields sit beside it as positions (stand-off annotation).
Positions count Python characters (Unicode code points), and `end` is not included, so
`text[start:end]` is always the exact text that a span covers.
"""

from collections.abc import Iterator
from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

# "b1" for a block, "b7.r2.c1" for a part of one.
BlockId = Annotated[str, Field(pattern=r"^[a-z]\d+(\.[a-z]\d+)*$")]
FieldName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
HexColor = Annotated[str, Field(pattern=r"^#[0-9a-f]{6}$")]

# The upper limits are the largest values Microsoft Word accepts.
MAX_FONT_SIZE_PT = 1638
MAX_LENGTH_PT = 1584
FontSize = Annotated[float, Field(gt=0, le=MAX_FONT_SIZE_PT)]
Spacing = Annotated[float, Field(ge=0, le=MAX_LENGTH_PT)]
ImageWidth = Annotated[float, Field(gt=0, le=MAX_LENGTH_PT)]

# Segments cannot contain dots, so a key can never climb out of its folder with "..".
StorageKey = Annotated[str, Field(pattern=r"^[a-z0-9_-]+(/[a-z0-9_-]+)*\.[a-z0-9]+$")]

# Word allows 63 columns. The limits stop a tiny file from describing an enormous table.
MAX_TABLE_COLUMNS = 100
MAX_TABLE_POSITIONS = 100_000  # rows x columns

Align = Literal["left", "center", "right", "justify"]
MarkKind = Literal["bold", "italic", "underline"]
PageNumberKind = Literal["current", "total"]


class IRModel(BaseModel):
    """Settings shared by every IR model."""

    model_config = ConfigDict(
        extra="forbid",  # an unknown key is an error, not silently dropped content
        frozen=True,  # changing text alone would make its positions wrong
        hide_input_in_errors=True,  # error messages reach logs, document text must not
    )


class Span(IRModel):
    """A range of characters in a block's text."""

    start: Annotated[int, Field(ge=0)]
    end: int

    @model_validator(mode="after")
    def _check_not_empty(self) -> Self:
        if self.end <= self.start:
            raise ValueError(f"span end {self.end} must be after start {self.start}")
        return self


class Mark(Span):
    """Formatting on part of the text. Marks may overlap: a word can be bold and italic."""

    kind: MarkKind


class Placeholder(Span):
    """Text that a field's value will replace."""

    field: FieldName


class PageNumber(Span):
    """Text that every page shows differently, such as the 1 and the 3 in "Page 1 of 3".

    The text keeps the number from the original file. A renderer puts the real one there.
    """

    kind: PageNumberKind


class Style(IRModel):
    """Block styling. A short allowed list, never free-form CSS. None means not specified."""

    align: Align | None = None
    font_size_pt: FontSize | None = None
    color: HexColor | None = None
    space_before_pt: Spacing | None = None
    space_after_pt: Spacing | None = None


class TextBlock(IRModel):
    """What every block with text has in common."""

    id: BlockId
    text: str
    style: Style = Style()
    marks: tuple[Mark, ...] = ()
    placeholders: tuple[Placeholder, ...] = ()
    page_numbers: tuple[PageNumber, ...] = ()

    @model_validator(mode="after")
    def _check_spans_inside_text(self) -> Self:
        for span in (*self.marks, *self.placeholders, *self.page_numbers):
            if span.end > len(self.text):
                raise ValueError(
                    f"span {span.start}-{span.end} is outside the text (length {len(self.text)})"
                )
        return self

    @model_validator(mode="after")
    def _check_replaced_text_does_not_overlap(self) -> Self:
        """Two things cannot replace the same characters. Marks replace nothing."""
        ordered = sorted((*self.placeholders, *self.page_numbers), key=lambda span: span.start)
        for left, right in pairwise(ordered):
            if right.start < left.end:
                raise ValueError(
                    f"spans {left.start}-{left.end} and {right.start}-{right.end} overlap"
                )
        return self


class Heading(TextBlock):
    type: Literal["heading"] = "heading"
    level: Annotated[int, Field(ge=1, le=6)]


class Paragraph(TextBlock):
    type: Literal["paragraph"] = "paragraph"


class ListItem(TextBlock):
    """One item. A sub-list is the items that follow with a higher level."""

    level: Annotated[int, Field(ge=0, le=8)] = 0
    ordered: bool = False


class ListBlock(IRModel):
    id: BlockId
    type: Literal["list"] = "list"
    start: Annotated[int, Field(ge=0)] = 1  # first number, for a list that continues another
    items: Annotated[tuple[ListItem, ...], Field(min_length=1)]


class TableCell(TextBlock):
    colspan: Annotated[int, Field(ge=1)] = 1
    rowspan: Annotated[int, Field(ge=1)] = 1


class Repeat(IRModel):
    """Copy one table row for every entry of a list field."""

    field: FieldName
    row: Annotated[int, Field(ge=0)]  # position in Table.rows, counted from 0


class Table(IRModel):
    """Rows of cells. A merged cell appears once, in the row where it starts."""

    id: BlockId
    type: Literal["table"] = "table"
    rows: Annotated[tuple[tuple[TableCell, ...], ...], Field(min_length=1)]
    header_rows: Annotated[int, Field(ge=0)] = 0
    repeat: Repeat | None = None

    @model_validator(mode="after")
    def _check_cells_form_a_rectangle(self) -> Self:
        filled = _fill_grid(self.rows)
        width = max((column for _, column in filled), default=-1) + 1
        # No position is filled twice, so the count matches only when there are no gaps.
        if width == 0 or len(filled) != width * len(self.rows):
            raise ValueError("table rows do not all have the same width")
        return self

    @model_validator(mode="after")
    def _check_row_numbers(self) -> Self:
        if self.header_rows > len(self.rows):
            raise ValueError(f"header_rows is {self.header_rows}, table has {len(self.rows)} rows")
        if self.repeat is None:
            return self
        if self.repeat.row >= len(self.rows):
            raise ValueError(f"repeat row {self.repeat.row} does not exist")
        for row_number, row in enumerate(self.rows[: self.repeat.row + 1]):
            for cell in row:
                if cell.rowspan > 1 and row_number + cell.rowspan > self.repeat.row:
                    raise ValueError(f"repeat row {self.repeat.row} is part of a vertical merge")
        return self


def _fill_grid(rows: tuple[tuple[TableCell, ...], ...]) -> set[tuple[int, int]]:
    """Return every (row, column) covered by a cell, or raise if two cells collide."""
    filled: set[tuple[int, int]] = set()
    for row_number, row in enumerate(rows):
        column = 0
        for cell in row:
            while (row_number, column) in filled:  # taken by a merged cell from above
                column += 1
            if row_number + cell.rowspan > len(rows):
                raise ValueError(f"cell {cell.id} continues below the last row")
            if column + cell.colspan > MAX_TABLE_COLUMNS:
                raise ValueError(f"table has more than {MAX_TABLE_COLUMNS} columns")
            if len(rows) * (column + cell.colspan) > MAX_TABLE_POSITIONS:
                raise ValueError(f"table has more than {MAX_TABLE_POSITIONS} positions")
            for covered_row in range(row_number, row_number + cell.rowspan):
                for covered_column in range(column, column + cell.colspan):
                    if (covered_row, covered_column) in filled:
                        raise ValueError(f"cell {cell.id} overlaps another cell")
                    filled.add((covered_row, covered_column))
            column += cell.colspan
    return filled


class Image(IRModel):
    """A reference to an image. The bytes are stored elsewhere under `key`."""

    id: BlockId
    type: Literal["image"] = "image"
    key: StorageKey
    width_pt: ImageWidth | None = None
    alt: str = ""


class PageBreak(IRModel):
    id: BlockId
    type: Literal["page_break"] = "page_break"


Block = Annotated[
    Heading | Paragraph | ListBlock | Table | Image | PageBreak, Field(discriminator="type")
]


class ValueField(IRModel):
    """A field that holds one value."""

    name: FieldName
    type: Literal["text", "number", "currency", "date"]
    required: bool = True
    sample: str | None = None


class ListField(IRModel):
    """A field that holds many entries, such as invoices. `fields` describes one entry."""

    name: FieldName
    type: Literal["list"] = "list"
    required: bool = True
    fields: Annotated[tuple[ValueField, ...], Field(min_length=1)]


FieldSpec = Annotated[ValueField | ListField, Field(discriminator="type")]


class Document(IRModel):
    """A whole document, or a template when it has fields."""

    ir_version: Literal[1] = 1
    header: tuple[Block, ...] = ()
    body: tuple[Block, ...] = ()
    footer: tuple[Block, ...] = ()
    fields: tuple[FieldSpec, ...] = ()

    def blocks(self) -> Iterator[Block]:
        """Every top-level block, in reading order."""
        yield from self.header
        yield from self.body
        yield from self.footer

    @model_validator(mode="after")
    def _check_ids_are_unique(self) -> Self:
        seen: set[str] = set()
        for block in self.blocks():
            ids = [part.id for part in text_parts(block)]
            if not isinstance(block, TextBlock):
                ids.append(block.id)
            for block_id in ids:
                if block_id in seen:
                    raise ValueError(f"block id {block_id} is used twice")
                seen.add(block_id)
        return self

    @model_validator(mode="after")
    def _check_field_names_are_unique(self) -> Self:
        seen: set[str] = set()
        for field in self.fields:
            inner = field.fields if isinstance(field, ListField) else ()
            for name in (field.name, *(entry.name for entry in inner)):
                if name in seen:
                    raise ValueError(f"field {name} is defined twice")
                seen.add(name)
        return self

    @model_validator(mode="after")
    def _check_fields_exist(self) -> Self:
        values = {field.name for field in self.fields if isinstance(field, ValueField)}
        lists = {
            field.name: {entry.name for entry in field.fields}
            for field in self.fields
            if isinstance(field, ListField)
        }
        for block in self.blocks():
            repeated: set[str] = set()  # ids of the cells in the repeating row
            entry_values: set[str] = set()
            if isinstance(block, Table) and block.repeat:
                if block.repeat.field not in lists:
                    raise ValueError(f"table {block.id} repeats an unknown list field")
                repeated = {cell.id for cell in block.rows[block.repeat.row]}
                entry_values = lists[block.repeat.field]
            for part in text_parts(block):
                usable = values | entry_values if part.id in repeated else values
                for placeholder in part.placeholders:
                    if placeholder.field not in usable:
                        raise ValueError(f"{part.id} cannot use field {placeholder.field}")
        return self


def text_parts(block: Block) -> Iterator[TextBlock]:
    """Every piece of text in a block: the block itself, its list items or its cells."""
    match block:
        case TextBlock():
            yield block
        case ListBlock():
            yield from block.items
        case Table():
            for row in block.rows:
                yield from row
