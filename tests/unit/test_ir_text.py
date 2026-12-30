"""Tests for the text part of the IR: spans, style, headings and paragraphs."""

from typing import Any

import pytest
from pydantic import ValidationError

from docuforge.core.ir import Heading, Mark, PageNumber, Paragraph, Placeholder, Span, Style

REMINDER = "Dear Asha Rao, your payment of INR 12,500 is due on 15 January 2027."


def make_reminder() -> Paragraph:
    """The example paragraph from section 6 of the design."""
    return Paragraph(
        id="b1",
        text=REMINDER,
        style=Style(align="left"),
        marks=(Mark(start=31, end=41, kind="bold"),),
        placeholders=(
            Placeholder(start=5, end=13, field="customer_name"),
            Placeholder(start=31, end=41, field="amount_due"),
            Placeholder(start=52, end=67, field="due_date"),
        ),
    )


def test_spans_cover_the_exact_text() -> None:
    block = make_reminder()

    covered = {p.field: block.text[p.start : p.end] for p in block.placeholders}

    assert covered == {
        "customer_name": "Asha Rao",
        "amount_due": "INR 12,500",
        "due_date": "15 January 2027",
    }


def test_json_round_trip_changes_nothing() -> None:
    block = make_reminder()

    assert Paragraph.model_validate_json(block.model_dump_json()) == block


def test_positions_count_characters_not_bytes() -> None:
    # In UTF-8 these characters take 2 to 4 bytes each. Each is one Python character.
    text = "₹500 😀 José"
    mark = Mark(start=7, end=11, kind="bold")

    block = Paragraph(id="b1", text=text, marks=(mark,))

    assert block.text[mark.start : mark.end] == "José"


@pytest.mark.parametrize(("start", "end"), [(-1, 3), (3, 3), (5, 2)])
def test_impossible_span_is_rejected(start: int, end: int) -> None:
    with pytest.raises(ValidationError):
        Span(start=start, end=end)


def test_span_may_end_at_the_last_character() -> None:
    Paragraph(id="b1", text="Hello", marks=(Mark(start=0, end=5, kind="bold"),))


@pytest.mark.parametrize(
    "spans",
    [
        {"marks": (Mark(start=0, end=6, kind="bold"),)},
        {"placeholders": (Placeholder(start=0, end=6, field="name"),)},
        {"page_numbers": (PageNumber(start=0, end=6, kind="current"),)},
    ],
)
def test_span_past_the_end_of_the_text_is_rejected(spans: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="outside the text"):
        Paragraph(id="b1", text="Hello", **spans)


def test_overlapping_placeholders_are_rejected_in_any_order() -> None:
    first = Placeholder(start=0, end=8, field="full_name")
    second = Placeholder(start=5, end=8, field="last_name")

    for placeholders in [(first, second), (second, first)]:
        with pytest.raises(ValidationError, match="overlap"):
            Paragraph(id="b1", text="Asha Rao", placeholders=placeholders)


def test_a_page_number_cannot_overlap_a_placeholder() -> None:
    with pytest.raises(ValidationError, match="overlap"):
        Paragraph(
            id="b1",
            text="Page 1",
            placeholders=(Placeholder(start=0, end=6, field="label"),),
            page_numbers=(PageNumber(start=5, end=6, kind="current"),),
        )


def test_touching_placeholders_are_allowed() -> None:
    Paragraph(
        id="b1",
        text="INR500",
        placeholders=(
            Placeholder(start=0, end=3, field="currency"),
            Placeholder(start=3, end=6, field="amount"),
        ),
    )


def test_marks_may_overlap() -> None:
    Paragraph(
        id="b1",
        text="Asha Rao",
        marks=(Mark(start=0, end=8, kind="bold"), Mark(start=5, end=8, kind="italic")),
    )


@pytest.mark.parametrize("name", ["", "Customer", "customer name", "1st_name", "{{x}}", "name\n"])
def test_bad_field_name_is_rejected(name: str) -> None:
    with pytest.raises(ValidationError):
        Placeholder(start=0, end=1, field=name)


@pytest.mark.parametrize(
    "style",
    [
        {"color": "red; background: url(http://example.com)"},
        {"color": "#ff0000\n"},
        {"align": "middle"},
        {"font_size_pt": 0},
        {"font_size_pt": float("nan")},
        {"space_after_pt": float("inf")},
        {"position": "absolute"},
    ],
)
def test_style_outside_the_allowed_list_is_rejected(style: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Style(**style)


@pytest.mark.parametrize("level", [0, 7])
def test_heading_level_must_be_1_to_6(level: int) -> None:
    with pytest.raises(ValidationError):
        Heading(id="b1", text="Invoice", level=level)


def test_text_cannot_be_changed_after_creation() -> None:
    block = make_reminder()

    with pytest.raises(ValidationError, match="frozen"):
        block.text = "Something else"


def test_error_messages_do_not_contain_document_text() -> None:
    with pytest.raises(ValidationError) as caught:
        Paragraph(id="b1", text="Secret", marks=(Mark(start=0, end=99, kind="bold"),))

    assert "Secret" not in str(caught.value)
