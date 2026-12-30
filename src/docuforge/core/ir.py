"""The Document IR: one typed description of a document, whatever format it came from.

Text is stored plain. Formatting and fields sit beside it as positions (stand-off annotation).
Positions count Python characters (Unicode code points), and `end` is not included, so
`text[start:end]` is always the exact text that a span covers.
"""

from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

# "b1" for a block, "b7.r2.c1" for a part of one.
BlockId = Annotated[str, Field(pattern=r"^[a-z]\d+(\.[a-z]\d+)*$")]
FieldName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]
HexColor = Annotated[str, Field(pattern=r"^#[0-9a-f]{6}$")]

# The upper limits are the largest values Microsoft Word accepts.
FontSize = Annotated[float, Field(gt=0, le=1638)]
Spacing = Annotated[float, Field(ge=0, le=1584)]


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

    kind: Literal["bold", "italic", "underline"]


class Placeholder(Span):
    """Text that a field's value will replace."""

    field: FieldName


class Style(IRModel):
    """Block styling. A short allowed list, never free-form CSS. None means not specified."""

    align: Literal["left", "center", "right", "justify"] | None = None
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

    @model_validator(mode="after")
    def _check_spans_inside_text(self) -> Self:
        for span in (*self.marks, *self.placeholders):
            if span.end > len(self.text):
                raise ValueError(
                    f"span {span.start}-{span.end} is outside the text (length {len(self.text)})"
                )
        return self

    @model_validator(mode="after")
    def _check_placeholders_do_not_overlap(self) -> Self:
        ordered = sorted(self.placeholders, key=lambda placeholder: placeholder.start)
        for left, right in pairwise(ordered):
            if right.start < left.end:
                raise ValueError(
                    f"placeholders {left.start}-{left.end} and {right.start}-{right.end} overlap"
                )
        return self


class Heading(TextBlock):
    type: Literal["heading"] = "heading"
    level: Annotated[int, Field(ge=1, le=6)]


class Paragraph(TextBlock):
    type: Literal["paragraph"] = "paragraph"
