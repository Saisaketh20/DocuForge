"""Rules that every renderer must follow in the same way."""

from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise

from docuforge.core.ir import ListBlock, ListItem, MarkKind, PageNumberKind, TextBlock


@dataclass(frozen=True)
class TextPiece:
    """A stretch of text with the same formatting from its first to its last character."""

    text: str
    kinds: frozenset[MarkKind] = frozenset()
    page_number: PageNumberKind | None = None


def split_text(part: TextBlock) -> Iterator[TextPiece]:
    """Cut the text wherever a span starts or ends.

    Marks may overlap, but tags in HTML and runs in Word may not. "one TWO three" with bold on
    "one TWO" and italic on "TWO three" becomes three pieces: bold, both, italic.
    """
    starts: defaultdict[int, list[MarkKind | PageNumberKind]] = defaultdict(list)
    ends: defaultdict[int, list[MarkKind | PageNumberKind]] = defaultdict(list)
    for span in (*part.marks, *part.page_numbers):
        starts[span.start].append(span.kind)
        ends[span.end].append(span.kind)
    mark_kinds = {mark.kind for mark in part.marks}

    active: Counter[MarkKind | PageNumberKind] = Counter()
    for start, end in pairwise(sorted({0, len(part.text), *starts, *ends})):
        active.subtract(ends[start])
        active.update(starts[start])
        kinds = {kind for kind, count in active.items() if count > 0}
        yield TextPiece(
            text=part.text[start:end],
            kinds=frozenset(kinds & mark_kinds),
            page_number=next(iter(kinds - mark_kinds), None),
        )


def number_items(block: ListBlock) -> Iterator[tuple[ListItem, int | None]]:
    """Each item with the number it shows, or None for a bullet."""
    deepest = max(item.level for item in block.items)
    last_numbers = [block.start - 1] + [0] * deepest
    for item in block.items:
        # Nested numbering starts again under every new item, as in Word.
        last_numbers[item.level + 1 :] = [0] * (deepest - item.level)
        if item.ordered:
            last_numbers[item.level] += 1
        yield item, last_numbers[item.level] if item.ordered else None
