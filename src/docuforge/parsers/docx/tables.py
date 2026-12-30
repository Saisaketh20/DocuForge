"""Turns a Word table into an IR table, where a merged cell appears once with its size."""

from collections.abc import Callable
from dataclasses import dataclass

from docx.oxml.xmlchemy import BaseOxmlElement

from docuforge.core.ir import Table, TableCell
from docuforge.parsers.common import check_table_size
from docuforge.parsers.docx.wordxml import children, content_with_tag, first_value, is_on, to_int


@dataclass
class _Cell:
    """A cell whose height is still growing while the rows below it are read."""

    content: TableCell
    colspan: int
    rowspan: int = 1


@dataclass(frozen=True)
class TableResult:
    table: Table | None  # None if the table has no cells
    is_uneven: bool = False
    hidden_cells: int = 0


class TableReader:
    def __init__(
        self,
        next_id: Callable[[], str],
        read_cell: Callable[[BaseOxmlElement], TableCell],
    ) -> None:
        self._next_id = next_id
        self._read_cell = read_cell
        self._hidden_cells = 0

    def read(self, table: BaseOxmlElement) -> TableResult:
        rows: list[list[_Cell]] = []
        widths: list[int] = []
        header_rows = 0
        merges: dict[int, _Cell] = {}  # merged cells that the next row may continue, by column

        for row in content_with_tag(table, "w:tr"):
            settings = children([row], "w:trPr")
            if children(settings, "w:del"):
                continue  # tracked deletion of a whole row
            if is_on(settings, "w:tblHeader") and header_rows == len(rows):
                header_rows += 1  # only rows at the top count as a header
            cells, width, merges = self._read_row(row, settings, merges)
            rows.append(cells)
            widths.append(width)

        full_width = max(widths, default=0)
        if full_width == 0:
            return TableResult(table=None)
        check_table_size(len(rows), full_width)
        for cells, width in zip(rows, widths, strict=True):
            if width < full_width:
                cells.append(self._empty_cell(full_width - width))
        return TableResult(
            table=Table(
                id=self._next_id(),
                rows=tuple(tuple(_finish(cell) for cell in cells) for cells in rows),
                header_rows=header_rows,
            ),
            is_uneven=min(widths) < full_width,
            hidden_cells=self._hidden_cells,
        )

    def _read_row(
        self, row: BaseOxmlElement, settings: list[BaseOxmlElement], merges: dict[int, _Cell]
    ) -> tuple[list[_Cell], int, dict[int, _Cell]]:
        cells: list[_Cell] = []
        next_merges: dict[int, _Cell] = {}
        column = 0

        skipped_before = to_int(first_value(settings, "w:gridBefore"), default=0)
        if skipped_before:
            cells.append(self._empty_cell(skipped_before))
            column += skipped_before

        for cell in content_with_tag(row, "w:tc"):
            cell_settings = children([cell], "w:tcPr")
            colspan = max(to_int(first_value(cell_settings, "w:gridSpan"), default=1), 1)
            merge = children(cell_settings, "w:vMerge")
            above = merges.get(column)
            # <w:vMerge w:val="restart"/> starts a merge, <w:vMerge/> continues it.
            continues = bool(merge) and first_value(cell_settings, "w:vMerge") != "restart"
            content = self._read_cell(cell)
            if continues and above is not None and above.colspan == colspan:
                above.rowspan += 1
                next_merges[column] = above
                self._hidden_cells += bool(content.text.strip())  # Word does not show this
            else:
                new = _Cell(content, colspan)
                cells.append(new)
                if merge:
                    next_merges[column] = new
            column += colspan

        skipped_after = to_int(first_value(settings, "w:gridAfter"), default=0)
        if skipped_after:
            cells.append(self._empty_cell(skipped_after))
            column += skipped_after
        return cells, column, next_merges

    def _empty_cell(self, colspan: int) -> _Cell:
        return _Cell(TableCell(id=self._next_id(), text=""), colspan)


def _finish(cell: _Cell) -> TableCell:
    return TableCell(
        id=cell.content.id,
        text=cell.content.text,
        style=cell.content.style,
        marks=cell.content.marks,
        colspan=cell.colspan,
        rowspan=cell.rowspan,
    )
