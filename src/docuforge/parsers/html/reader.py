"""Reads an HTML page into blocks.

Loose text and block elements can be mixed in HTML. So text is collected until a block element
starts or ends, and then becomes a paragraph.
"""

import base64
import re
from collections import Counter
from dataclasses import dataclass
from itertools import count

from bs4 import NavigableString, Tag
from bs4.element import PreformattedString

from docuforge.core.ir import (
    MAX_LENGTH_PT,
    Block,
    Heading,
    Image,
    ListItem,
    PageBreak,
    Paragraph,
    Table,
    TableCell,
    TextBlock,
)
from docuforge.errors import InvalidFileError
from docuforge.parsers.base import WarningCode
from docuforge.parsers.common import (
    ListEntry,
    Piece,
    TextBuilder,
    group_lists,
    image_key,
    join_text,
    to_cell,
)
from docuforge.parsers.html.formatting import BLOCKS, Format, parse_css, to_points
from docuforge.parsers.html.grid import Span, fit_to_grid

MAX_DEPTH = 100
MAX_LIST_LEVEL = 8

# Nothing in these is part of the visible page.
IGNORED = {"head", "script", "style", "template", "noscript", "title", "meta", "link", "param"}
UNSUPPORTED = {
    **dict.fromkeys(("svg", "canvas", "iframe", "object", "embed", "video"), WarningCode.IMAGE),
    **dict.fromkeys(("input", "select", "textarea", "button"), WarningCode.FORM_CONTROL),
    "math": WarningCode.EQUATION,
}
TABLE_SECTIONS = {"thead", "tbody", "tfoot"}


@dataclass(frozen=True)
class _ListContext:
    """Where nested lists are, while the items of a list are read."""

    list_id: str
    level: int
    next_top_number: int


@dataclass(frozen=True)
class _Cell:
    tag: Tag
    format: Format
    span: Span


@dataclass(frozen=True)
class _Row:
    cells: list[_Cell]
    is_header: bool


class HtmlReader:
    """Reads one page. Holds the state that a single parse needs."""

    def __init__(self) -> None:
        self.warnings: Counter[WarningCode] = Counter()
        self.images: dict[str, bytes] = {}
        self._numbers = count(1)
        self._depth = 0
        self._list: _ListContext | None = None
        self._pieces: list[Piece] = []
        self._text = TextBuilder()
        self._text_format = Format()  # formatting of the block that is being collected

    def read(self, root: Tag) -> list[Block]:
        return list(group_lists(self._collect(root, Format()), self._next_id))

    def _next_id(self) -> str:
        """A temporary id. The normalizer assigns the final ones."""
        return f"b{next(self._numbers)}"

    def _collect(self, parent: Tag, fmt: Format) -> list[Piece]:
        """Read everything inside `parent` separately from what surrounds it."""
        outer = self._pieces, self._text, self._text_format
        self._pieces, self._text = [], TextBuilder()
        self._read_children(parent, fmt)
        self._finish_block()
        pieces = self._pieces
        self._pieces, self._text, self._text_format = outer
        return pieces

    def _read_children(self, parent: Tag, fmt: Format) -> None:
        self._depth += 1
        if self._depth > MAX_DEPTH:
            raise InvalidFileError("The HTML document has too many tags inside each other.")
        for child in parent.children:
            self._read_node(child, fmt)
        self._depth -= 1

    def _read_node(self, node: Tag | NavigableString, fmt: Format) -> None:
        if isinstance(node, Tag):
            self._read_tag(node, fmt)
        elif not isinstance(node, PreformattedString):  # a comment or a doctype
            self._add_text(str(node), fmt)

    def _read_tag(self, tag: Tag, outer: Format) -> None:
        name = tag.name
        if name in IGNORED:
            return
        fmt = outer.inside(tag)
        if fmt.hidden:
            has_content = tag.name == "img" or tag.find("img") or tag.get_text(strip=True)
            self.warnings[WarningCode.HIDDEN_TEXT] += bool(has_content)
            return
        css = parse_css(tag["style"]) if tag.get("style") else {}
        if _breaks_page(css, "before"):
            self._finish_block()
            self._pieces.append(PageBreak(id=self._next_id()))

        if name in UNSUPPORTED:
            self.warnings[UNSUPPORTED[name]] += 1
        elif name == "br":
            self._text.add("\n", sorted(fmt.kinds))  # bold text over two lines is one mark
        elif name == "img":
            self._read_image(tag, css)
        elif name == "table":
            self._finish_block()
            self._read_table(tag, fmt)
        elif name in ("ul", "ol", "menu"):
            self._finish_block()
            self._read_list(tag, fmt)
        elif name in BLOCKS:
            self._finish_block()
            self._read_children(tag, fmt)
            self._finish_block()
        else:
            # Inline, or a tag we do not know. Its content is read, never skipped.
            self.warnings[WarningCode.LINK_ADDRESS] += name == "a" and tag.has_attr("href")
            self._read_children(tag, fmt)

        if _breaks_page(css, "after"):
            self._finish_block()
            self._pieces.append(PageBreak(id=self._next_id()))

    # Text

    def _add_text(self, text: str, fmt: Format) -> None:
        if not fmt.keeps_whitespace:
            # In HTML source, a line break is only a space. The visible one is <br>.
            text = re.sub(r"[ \t\r\n\f]+", " ", text)
        if not text.isspace():
            self.warnings[WarningCode.TEXT_EFFECT] += fmt.has_effect
            if not self._text.text.strip():
                self._text_format = fmt
        self._text.add(text, sorted(fmt.kinds), fmt.font_size_pt, fmt.color)

    def _finish_block(self) -> None:
        """Turn the text collected so far into a paragraph or heading."""
        text, fmt = self._text, self._text_format
        self._text = TextBuilder()
        self._pieces += text.images_before
        if text.text.strip():
            base = TextBlock(
                id=self._next_id(),
                text=text.text,
                marks=tuple(text.marks),
                style=fmt.block_style(text.font_size_pt, text.color),
            )
            if fmt.heading_level is None:
                self._pieces.append(Paragraph(**dict(base)))
            else:
                self._pieces.append(Heading(**dict(base), level=fmt.heading_level))
        self._pieces += text.images_after

    # Images

    def _read_image(self, tag: Tag, css: dict[str, str]) -> None:
        """Keep an image that is inside the file itself. Others are never downloaded."""
        data = _decode_data_url(tag.get("src") or "")
        key = image_key(data)
        if key is None:
            self.warnings[WarningCode.IMAGE] += 1
            return
        self.images[key] = data
        width = css.get("width") or f"{(tag.get('width') or '').removesuffix('px')}px"
        self._text.add_image(
            Image(
                id=self._next_id(),
                key=key,
                width_pt=to_points(width, MAX_LENGTH_PT) or None,
                alt=tag.get("alt") or "",
            )
        )

    # Lists

    def _read_list(self, tag: Tag, fmt: Format) -> None:
        outer = self._list
        level = outer.level + 1 if outer else 0
        list_id = outer.list_id if outer else self._next_id()
        ordered = tag.name == "ol"
        has_plain_numbers = not ordered or _has_plain_numbers(tag)
        number = _to_int(tag.get("start"), default=1) - 1

        for child in tag.children:
            is_item = isinstance(child, Tag) and child.name == "li"
            if not is_item or fmt.inside(child).hidden:
                # A list directly inside a list is invalid HTML, but common.
                self._list = _ListContext(
                    list_id, level, outer.next_top_number if outer else number + 1
                )
                self._read_node(child, fmt)
                self._list = outer
                continue

            self._finish_block()
            number = _to_int(child.get("value"), default=number + 1)
            self.warnings[WarningCode.NUMBER_STYLE] += not has_plain_numbers
            self._list = _ListContext(
                list_id, level, outer.next_top_number if outer else number + 1
            )
            pieces = self._collect(child, fmt.inside(child))
            self._list = outer

            # All text of an <li> is one item. Nested lists, tables and images follow it.
            text = join_text((p for p in pieces if isinstance(p, TextBlock)), self._next_id())
            item = ListItem(**dict(text), level=min(level, MAX_LIST_LEVEL), ordered=ordered)
            top_number = outer.next_top_number if outer else number
            self._pieces.append(ListEntry(item, list_id, top_number))
            self._pieces += [piece for piece in pieces if not isinstance(piece, TextBlock)]
        self._finish_block()

    # Tables

    def _read_table(self, table: Tag, fmt: Format) -> None:
        outer_list, self._list = self._list, None
        sections: dict[str, list[_Row]] = {"thead": [], "tbody": [], "tfoot": []}
        self._read_rows(table, fmt, "tbody", sections)
        self._finish_block()  # a caption, or text between the rows, goes before the table
        rows = sections["thead"] + sections["tbody"] + sections["tfoot"]
        cells = [cell for row in rows for cell in row.cells]
        if len(cells) == 1:
            # A single cell is a frame around content and not a table. Emails often use it.
            self._pieces += self._collect(cells[0].tag, cells[0].format)
        elif cells:
            self._pieces.append(self._to_table(rows))
        self._list = outer_list

    def _read_rows(
        self, parent: Tag, fmt: Format, section: str, sections: dict[str, list[_Row]]
    ) -> None:
        for child in parent.children:
            name = child.name if isinstance(child, Tag) else None
            if name in TABLE_SECTIONS and not fmt.inside(child).hidden:
                self._read_rows(child, fmt.inside(child), name, sections)
            elif name == "tr" and not fmt.inside(child).hidden:
                self._finish_block()
                cells = self._read_row(child, fmt.inside(child))
                all_headers = bool(cells) and all(cell.tag.name == "th" for cell in cells)
                sections[section].append(_Row(cells, section == "thead" or all_headers))
            elif name not in ("colgroup", "col"):
                self._read_node(child, fmt)

    def _read_row(self, row: Tag, fmt: Format) -> list[_Cell]:
        cells: list[_Cell] = []
        for child in row.children:
            is_cell = isinstance(child, Tag) and child.name in ("td", "th")
            if is_cell and not fmt.inside(child).hidden:
                self._finish_block()  # so that stray text around cells is not glued together
                span = Span(
                    colspan=max(_to_int(child.get("colspan"), default=1), 1),
                    rowspan=_to_int(child.get("rowspan"), default=1),
                )
                cells.append(_Cell(child, fmt.inside(child), span))
            else:
                self._read_node(child, fmt)
        return cells

    def _to_table(self, rows: list[_Row]) -> Table:
        grid = fit_to_grid([[cell.span for cell in row.cells] for row in rows])
        self.warnings[WarningCode.UNEVEN_TABLE] += any(row.gaps for row in grid)
        header_rows = next((n for n, row in enumerate(rows) if not row.is_header), len(rows))
        return Table(
            id=self._next_id(),
            header_rows=header_rows,
            rows=tuple(
                (
                    *(
                        self._to_cell(cell, span)
                        for cell, span in zip(row.cells, fitted.spans, strict=True)
                    ),
                    *(
                        TableCell(id=self._next_id(), text="", colspan=width)
                        for width in fitted.gaps
                    ),
                )
                for row, fitted in zip(rows, grid, strict=True)
            ),
        )

    def _to_cell(self, cell: _Cell, span: Span) -> TableCell:
        blocks = list(group_lists(self._collect(cell.tag, cell.format), self._next_id))
        content = to_cell(blocks, self._next_id(), self.warnings)
        return TableCell(**(dict(content) | {"colspan": span.colspan, "rowspan": span.rowspan}))


def _has_plain_numbers(tag: Tag) -> bool:
    """Whether an ordered list counts 1, 2, 3 and not, for example, a, b, c."""
    css = parse_css(tag["style"]) if tag.get("style") else {}
    style = css.get("list-style-type", "decimal" if tag.get("type", "1") == "1" else "other")
    return style == "decimal" and not tag.has_attr("reversed")


def _breaks_page(css: dict[str, str], side: str) -> bool:
    return css.get(f"page-break-{side}") == "always" or css.get(f"break-{side}") == "page"


def _decode_data_url(url: str) -> bytes:
    """The bytes of an image written into the page itself, or nothing for any other URL."""
    header, _, payload = url.strip().partition(",")
    if not re.fullmatch(r"data:[^,]*;base64", header, re.IGNORECASE):
        return b""
    try:
        return base64.b64decode(payload)
    except ValueError:
        return b""


def _to_int(value: str | None, default: int) -> int:
    return int(value) if value and re.fullmatch(r"[0-9]{1,6}", value.strip()) else default
