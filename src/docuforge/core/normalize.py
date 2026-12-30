"""Turns the raw IR from a parser into clean IR: tidy whitespace, merged marks, final ids.

Runs before field detection. After it, only a user's own edit may change the text.
"""

import unicodedata
from collections.abc import Iterable, Iterator
from itertools import accumulate, count

from docuforge.core.ir import (
    Block,
    Document,
    Image,
    IRModel,
    ListBlock,
    Mark,
    PageBreak,
    Span,
    Table,
    TextBlock,
)

LINE_BREAKS = frozenset("\n\r\v\f\x85\u2028\u2029")

# Zero-width space, byte order mark, soft hyphen. The zero-width joiners U+200C and U+200D
# are not here on purpose: Indian scripts and emoji need them.
INVISIBLE = frozenset("\u200b\ufeff\u00ad")


def normalize(document: Document) -> Document:
    """Return a clean copy with ids b1, b2, ... counted through header, body and footer."""
    if document.fields:
        raise ValueError("normalize must run before fields are added")
    numbers = count(1)
    return Document(
        header=tuple(_normalize_blocks(document.header, numbers)),
        body=tuple(_normalize_blocks(document.body, numbers)),
        footer=tuple(_normalize_blocks(document.footer, numbers)),
    )


def _normalize_blocks(blocks: Iterable[Block], numbers: Iterator[int]) -> Iterator[Block]:
    for block in blocks:
        if isinstance(block, TextBlock) and not clean_text(block.text)[0]:
            continue  # an empty paragraph, used in Word as vertical space
        yield _normalize_block(block, f"b{next(numbers)}")


def _normalize_block(block: Block, block_id: str) -> Block:
    match block:
        case TextBlock():
            return _normalize_text(block, block_id)
        case ListBlock():
            # Empty items stay: removing one would renumber the items after it.
            items = tuple(
                _normalize_text(item, f"{block_id}.i{number}")
                for number, item in enumerate(block.items, start=1)
            )
            return _rebuild(block, id=block_id, items=items)
        case Table():
            rows = tuple(
                tuple(
                    _normalize_text(cell, f"{block_id}.r{row_number}.c{cell_number}")
                    for cell_number, cell in enumerate(row, start=1)
                )
                for row_number, row in enumerate(block.rows, start=1)
            )
            return _rebuild(block, id=block_id, rows=rows)
        case Image():
            return _rebuild(block, id=block_id, alt=clean_text(block.alt)[0])
        case PageBreak():
            return _rebuild(block, id=block_id)


def _normalize_text[T: TextBlock](part: T, part_id: str) -> T:
    text, positions = clean_text(part.text)
    return _rebuild(
        part,
        id=part_id,
        text=text,
        marks=_merge_marks(_move_spans(part.marks, positions)),
        page_numbers=tuple(_move_spans(part.page_numbers, positions)),
    )


def _rebuild[M: IRModel](model: M, **changes: object) -> M:
    """Copy with changes, running every check again. Pydantic's model_copy skips them."""
    return type(model).model_validate(dict(model) | changes)


def clean_text(text: str) -> tuple[str, list[int]]:
    """Return the clean text and a map from old positions to new ones.

    The map has one entry per character plus one for the end of the text, so a span
    moves with `positions[start]` and `positions[end]`.
    """
    output: list[str] = []  # what each old character becomes: one character or nothing
    kept: list[int] = []  # indexes in `output` that are not empty
    for index, char in enumerate(text):
        new = _replace_char(char)
        if char == "\n" and text[index - 1 : index] == "\r":
            new = ""  # Windows line ending: the "\r" already became the line break
        previous = output[kept[-1]] if kept else "\n"
        if new == " " and previous in (" ", "\n"):
            new = ""  # repeated space, or space at the start of a line
        elif new == "\n":
            if previous == " ":
                output[kept.pop()] = ""  # space at the end of a line
            if not kept:
                new = ""  # line break before any text
        output.append(new)
        if new:
            kept.append(index)
    while kept and output[kept[-1]] in (" ", "\n"):
        output[kept.pop()] = ""
    return "".join(output), [0, *accumulate(len(piece) for piece in output)]


def _replace_char(char: str) -> str:
    if char in LINE_BREAKS:
        return "\n"
    if char.isspace():  # includes tabs and non-breaking spaces
        return " "
    if char in INVISIBLE or unicodedata.category(char) == "Cc":
        return ""  # PostgreSQL and DOCX files reject control characters such as NUL
    return char


def _move_spans[S: Span](spans: Iterable[S], positions: list[int]) -> Iterator[S]:
    for span in spans:
        start, end = positions[span.start], positions[span.end]
        if start < end:  # otherwise all the characters in the span were removed
            yield _rebuild(span, start=start, end=end)


def _merge_marks(marks: Iterable[Mark]) -> tuple[Mark, ...]:
    """Join marks of the same kind that touch or overlap. Word often splits one into many."""
    merged: list[Mark] = []
    for mark in sorted(marks, key=lambda mark: (mark.kind, mark.start)):
        last = merged[-1] if merged else None
        if last and last.kind == mark.kind and mark.start <= last.end:
            end = max(last.end, mark.end)
            merged[-1] = Mark(start=last.start, end=end, kind=mark.kind)
        else:
            merged.append(mark)
    return tuple(sorted(merged, key=lambda mark: (mark.start, mark.end, mark.kind)))
