"""Rules that every parser must follow in the same way."""

from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from hashlib import sha256

from docuforge.core.ir import (
    MAX_TABLE_COLUMNS,
    MAX_TABLE_POSITIONS,
    Block,
    Image,
    ListBlock,
    ListItem,
    Mark,
    MarkKind,
    PageNumber,
    PageNumberKind,
    Style,
    Table,
    TableCell,
    TextBlock,
    text_parts,
)
from docuforge.errors import InvalidFileError
from docuforge.parsers.base import ParseWarning, WarningCode

# The first bytes decide the type. The name and type stated in the file could be wrong.
IMAGE_SIGNATURES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"GIF8": "gif"}


@dataclass
class TextBuilder:
    """Collects the text of one block, piece by piece, together with its spans."""

    text: str = ""
    marks: list[Mark] = field(default_factory=list)
    page_numbers: list[PageNumber] = field(default_factory=list)
    images_before: list[Image] = field(default_factory=list)
    images_after: list[Image] = field(default_factory=list)
    _font_sizes: set[float | None] = field(default_factory=set)
    _colors: set[str | None] = field(default_factory=set)

    def add(
        self,
        text: str,
        kinds: Iterable[MarkKind] = (),
        font_size_pt: float | None = None,
        color: str | None = None,
    ) -> None:
        if not text:
            return
        start = len(self.text)
        self.text += text
        self.marks += [Mark(start=start, end=len(self.text), kind=kind) for kind in kinds]
        if not text.isspace():
            self._font_sizes.add(font_size_pt)
            self._colors.add(color)

    def add_page_number(self, start: int, kind: PageNumberKind) -> None:
        """Everything from `start` to the end of the text so far is a page number."""
        self.page_numbers.append(PageNumber(start=start, end=len(self.text), kind=kind))

    def add_image(self, image: Image) -> None:
        """An image is a block of its own. It goes beside the text and never splits it."""
        (self.images_after if self.text.strip() else self.images_before).append(image)

    @property
    def font_size_pt(self) -> float | None:
        """The size, if all of the text has the same one. The IR keeps one per block."""
        return next(iter(self._font_sizes)) if len(self._font_sizes) == 1 else None

    @property
    def color(self) -> str | None:
        return next(iter(self._colors)) if len(self._colors) == 1 else None


@dataclass(frozen=True)
class ListEntry:
    """A list item that still has to be grouped with its neighbours."""

    item: ListItem
    list_id: str
    top_number: int  # number of this item, or of the next top-level item if this is nested


Piece = Block | ListEntry


def group_lists(pieces: Iterable[Piece], next_id: Callable[[], str]) -> Iterator[Block]:
    """Join neighbouring items of the same list into one list block."""
    entries: list[ListEntry] = []
    for piece in pieces:
        is_entry = isinstance(piece, ListEntry)
        if entries and not (is_entry and piece.list_id == entries[0].list_id):
            yield _to_list(entries, next_id())
            entries = []
        if is_entry:
            entries.append(piece)
        else:
            yield piece
    if entries:
        yield _to_list(entries, next_id())


def _to_list(entries: list[ListEntry], block_id: str) -> ListBlock:
    is_numbered = any(entry.item.ordered and entry.item.level == 0 for entry in entries)
    return ListBlock(
        id=block_id,
        start=entries[0].top_number if is_numbered else 1,
        items=tuple(entry.item for entry in entries),
    )


def join_text(parts: Iterable[TextBlock], block_id: str) -> TextBlock:
    """Several blocks as one text, with a line break between them. Empty ones are left out."""
    text = ""
    marks: list[Mark] = []
    page_numbers: list[PageNumber] = []
    styles: list[Style] = []
    for part in parts:
        if not part.text.strip():
            continue
        text += "\n" if text else ""
        offset = len(text)
        marks += [
            Mark(start=offset + mark.start, end=offset + mark.end, kind=mark.kind)
            for mark in part.marks
        ]
        page_numbers += [
            PageNumber(start=offset + number.start, end=offset + number.end, kind=number.kind)
            for number in part.page_numbers
        ]
        text += part.text
        styles.append(part.style)
    same_style = bool(styles) and all(style == styles[0] for style in styles)
    style = styles[0] if same_style else Style()
    return TextBlock(
        id=block_id,
        text=text,
        marks=tuple(marks),
        page_numbers=tuple(page_numbers),
        style=style,
    )


def to_cell(blocks: Sequence[Block], cell_id: str, warnings: Counter[WarningCode]) -> TableCell:
    """A cell holds only text. Anything else in it is flattened or left out, and reported."""
    for block in blocks:
        if isinstance(block, Image):
            warnings[WarningCode.IMAGE] += 1
        elif isinstance(block, ListBlock | Table):
            warnings[WarningCode.CELL_LAYOUT] += 1
    parts = (part for block in blocks for part in text_parts(block))
    return TableCell(**dict(join_text(parts, cell_id)))


def check_table_size(rows: int, columns: int) -> None:
    """Refuse a table that would use too much memory. A tiny file can describe one."""
    if columns > MAX_TABLE_COLUMNS or rows * columns > MAX_TABLE_POSITIONS:
        raise InvalidFileError(
            f"A table is too large. The limits are {MAX_TABLE_COLUMNS} columns "
            f"and {MAX_TABLE_POSITIONS} cells."
        )


def image_key(data: bytes) -> str | None:
    """A storage key made from the content, or None if this is not an image we accept.

    An image that is used on ten pages gets one key, so it is stored once.
    """
    for signature, extension in IMAGE_SIGNATURES.items():
        if data.startswith(signature):
            return f"images/{sha256(data).hexdigest()}.{extension}"
    return None


def used_images(blocks: Iterable[Block], images: dict[str, bytes]) -> dict[str, bytes]:
    used = {block.key for block in blocks if isinstance(block, Image)}
    return {key: data for key, data in images.items() if key in used}


def to_warnings(counts: Counter[WarningCode]) -> tuple[ParseWarning, ...]:
    return tuple(ParseWarning(code, number) for code, number in sorted(counts.items()) if number)
