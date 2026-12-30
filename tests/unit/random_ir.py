"""Random valid documents, to test that a renderer loses nothing. All text is nonsense."""

import random
from itertools import count

from docuforge.core.ir import (
    Block,
    Document,
    Heading,
    Image,
    ListBlock,
    ListItem,
    Mark,
    PageBreak,
    Paragraph,
    Style,
    Table,
    TableCell,
    TextBlock,
)
from docuforge.core.normalize import clean_text, normalize
from docuforge.parsers.common import image_key

PNG = b"\x89PNG\r\n\x1a\n not a real picture"
PNG_KEY = image_key(PNG) or ""
WORDS = [
    *("Asha", "Rao", "₹1,200.50", "José", "नमस्ते", "😀", "a<b", "</p>", "&amp;", "&", "{{ name }}"),
    *("{% if %}", '"quoted"', "it's", "<script>alert(1)</script>", "<!--", "-->", "\\n", "\n", "="),
]


class RandomDocument:
    def __init__(self, seed: int) -> None:
        self._rng = random.Random(seed)
        self._ids = count(1)

    def build(self) -> Document:
        rng = self._rng
        return normalize(
            Document(
                header=tuple(self._block() for _ in range(rng.randint(0, 2))),
                body=tuple(self._block() for _ in range(rng.randint(1, 8))),
                footer=tuple(self._block() for _ in range(rng.randint(0, 2))),
            )
        )

    def _id(self) -> str:
        return f"x{next(self._ids)}"

    def _block(self) -> Block:
        kind = self._rng.choice(["heading", "paragraph", "list", "table", "image", "break"])
        if kind == "heading":
            return Heading(**dict(self._text()), level=self._rng.randint(1, 6))
        if kind == "paragraph":
            return Paragraph(**dict(self._text()))
        if kind == "list":
            return self._list()
        if kind == "table":
            return self._table()
        if kind == "image":
            width = self._rng.choice([None, 90, 120.5])
            return Image(id=self._id(), key=PNG_KEY, width_pt=width, alt='A "logo" <b>')
        return PageBreak(id=self._id())

    def _text(self, may_be_empty: bool = False) -> TextBlock:
        rng = self._rng
        if may_be_empty and rng.random() < 0.2:
            return TextBlock(id=self._id(), text="")
        text = clean_text(" ".join(rng.choices(WORDS, k=rng.randint(1, 8))))[0] or "x"
        marks = []
        for _ in range(rng.randint(0, 4)):
            start = rng.randrange(len(text))
            end = rng.randint(start + 1, len(text))
            kind = rng.choice(["bold", "italic", "underline"])
            marks.append(Mark(start=start, end=end, kind=kind))
        style = Style(
            align=rng.choice([None, "left", "center", "right", "justify"]),
            font_size_pt=rng.choice([None, 10.5, 14]),
            color=rng.choice([None, "#1a2b3c"]),
            space_before_pt=rng.choice([None, 0, 6]),
            space_after_pt=rng.choice([None, 12.25]),
        )
        return TextBlock(id=self._id(), text=text, marks=tuple(marks), style=style)

    def _list(self) -> ListBlock:
        rng = self._rng
        top_is_ordered = rng.random() < 0.5
        items: list[ListItem] = []
        for _ in range(rng.randint(1, 7)):
            level = rng.randint(0, min(items[-1].level + 1, 8)) if items else 0
            ordered = top_is_ordered if level == 0 else rng.random() < 0.5
            text = self._text(may_be_empty=True)
            items.append(ListItem(**dict(text), level=level, ordered=ordered))
        start = rng.randint(0, 5) if top_is_ordered else 1
        return ListBlock(id=self._id(), start=start, items=tuple(items))

    def _table(self) -> Table:
        """Two or more cells with random merges, but at least one cell starting in each row."""
        rng = self._rng
        height, width = rng.randint(1, 5), rng.randint(2, 5)
        taken: set[tuple[int, int]] = set()
        rows: list[tuple[TableCell, ...]] = []
        for row in range(height):
            cells: list[TableCell] = []
            for column in range(width):
                if (row, column) in taken:
                    continue
                colspan = rowspan = 1
                if column > 0:  # the first column has no merges, so no row is empty
                    while column + colspan < width and (row, column + colspan) not in taken:
                        if rng.random() < 0.7:
                            break
                        colspan += 1
                    rowspan = rng.randint(1, height - row) if rng.random() < 0.3 else 1
                for r in range(row, row + rowspan):
                    taken.update((r, c) for c in range(column, column + colspan))
                text = self._text(may_be_empty=True)
                cells.append(TableCell(**dict(text), colspan=colspan, rowspan=rowspan))
            rows.append(tuple(cells))
        return Table(id=self._id(), rows=tuple(rows), header_rows=rng.randint(0, height))
