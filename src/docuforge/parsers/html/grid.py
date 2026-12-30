"""Places HTML table cells on a grid, as a browser does.

HTML allows tables that do not add up: rows of different length, or cells that overlap. The
IR does not, so this finds sizes that fit and the gaps that need empty cells.
"""

from dataclasses import dataclass

from docuforge.parsers.common import check_table_size


@dataclass(frozen=True)
class Span:
    colspan: int
    rowspan: int  # 0 means "down to the last row"


@dataclass(frozen=True)
class GridRow:
    spans: list[Span]  # the corrected size of each cell in this row
    gaps: list[int]  # widths of the empty cells to add at the end


def fit_to_grid(rows: list[list[Span]]) -> list[GridRow]:
    height = len(rows)
    filled: set[tuple[int, int]] = set()
    fitted: list[list[Span]] = []
    width = 0
    for row_number, row in enumerate(rows):
        spans: list[Span] = []
        column = 0
        for span in row:
            while (row_number, column) in filled:  # taken by a cell from a row above
                column += 1
            check_table_size(height, column + span.colspan)
            colspan = 1
            while colspan < span.colspan and (row_number, column + colspan) not in filled:
                colspan += 1
            rowspan = min(span.rowspan or height, height - row_number)
            filled.update(
                (row_number + down, column + right)
                for down in range(rowspan)
                for right in range(colspan)
            )
            spans.append(Span(colspan, rowspan))
            column += colspan
            width = max(width, column)
        fitted.append(spans)
    return [
        GridRow(spans, _gaps(filled, row_number, width)) for row_number, spans in enumerate(fitted)
    ]


def _gaps(filled: set[tuple[int, int]], row_number: int, width: int) -> list[int]:
    """Widths of the unfilled stretches in a row, from left to right."""
    gaps: list[int] = []
    previous_is_free = False
    for column in range(width):
        is_free = (row_number, column) not in filled
        if is_free and previous_is_free:
            gaps[-1] += 1
        elif is_free:
            gaps.append(1)
        previous_is_free = is_free
    return gaps
