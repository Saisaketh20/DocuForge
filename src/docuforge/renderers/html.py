"""Writes the Document IR as one HTML page that needs no other file.

The page is page.html.j2, a fixed template written by the developer. Document text is only ever
a value given to it, so text such as "{{ name }}" or "<script>" is shown and never run.
"""

import base64
from collections.abc import Mapping
from dataclasses import dataclass, field

from jinja2 import PackageLoader, StrictUndefined
from jinja2.sandbox import ImmutableSandboxedEnvironment

from docuforge.core.ir import Document, Heading, Image, ListBlock, ListItem, Style, Table
from docuforge.errors import RenderError
from docuforge.renderers.common import number_items, split_text

IMAGE_TYPES = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif"}
INDENT_PT = 24


class HtmlRenderer:
    def __init__(self) -> None:
        environment = ImmutableSandboxedEnvironment(
            loader=PackageLoader("docuforge", "renderers"),
            autoescape=True,
            undefined=StrictUndefined,  # a typing mistake in the template is an error
            trim_blocks=True,
            lstrip_blocks=True,
        )
        environment.globals.update(
            split_text=split_text,
            to_css=to_css,
            to_length=to_length,
            nest_list=nest_list,
            has_separate_header=has_separate_header,
        )
        self._page = environment.get_template("page.html.j2")

    def render(self, document: Document, images: Mapping[str, bytes]) -> bytes:
        urls = {
            block.key: to_data_url(block, images)
            for block in document.blocks()
            if isinstance(block, Image)
        }
        page = self._page.render(document=document, title=to_title(document), image_urls=urls)
        return page.encode("utf-8")


def to_title(document: Document) -> str:
    headings = (block.text for block in document.body if isinstance(block, Heading))
    return " ".join(next(headings, "Document").split())


def to_data_url(image: Image, images: Mapping[str, bytes]) -> str:
    """The image itself written as a URL, so that the page never loads anything."""
    media_type = IMAGE_TYPES.get(image.key.rpartition(".")[2])
    if image.key not in images or media_type is None:
        raise RenderError(f"The image in block {image.id} is missing or has an unknown type.")
    return f"data:{media_type};base64,{base64.b64encode(images[image.key]).decode('ascii')}"


def to_css(style: Style) -> str:
    """Safe to put in a page, because the IR allows only numbers, colours and known words."""
    lengths = {
        "font-size": style.font_size_pt,
        "margin-top": style.space_before_pt,
        "margin-bottom": style.space_after_pt,
    }
    css = {"text-align": style.align, "color": style.color} | {
        name: to_length(points) for name, points in lengths.items() if points is not None
    }
    return "; ".join(f"{name}: {value}" for name, value in css.items() if value is not None)


def to_length(points: float) -> str:
    return f"{points:.4f}".rstrip("0").rstrip(".") + "pt"


def has_separate_header(table: Table) -> bool:
    """Whether the header rows can go in <thead>. A merged cell cannot leave it."""
    header = table.rows[: table.header_rows]
    return bool(header) and all(
        number + cell.rowspan <= table.header_rows
        for number, row in enumerate(header)
        for cell in row
    )


# Lists


@dataclass
class HtmlItem:
    item: ListItem
    lists: list["HtmlList"] = field(default_factory=list)


@dataclass
class HtmlList:
    """One <ol> or <ul>. HTML puts a sub-list inside the item above it."""

    level: int
    ordered: bool
    start: int
    indent_pt: int  # extra space when a level is skipped, for example from 0 to 2
    items: list[HtmlItem] = field(default_factory=list)


def nest_list(block: ListBlock) -> list[HtmlList]:
    """Turn items with levels into lists inside lists."""
    top_lists: list[HtmlList] = []
    open_lists: list[HtmlList] = []  # from the outermost to the innermost
    for item, number in number_items(block):
        while open_lists and open_lists[-1].level > item.level:
            open_lists.pop()
        if open_lists and open_lists[-1].level == item.level:
            if open_lists[-1].ordered != item.ordered:
                open_lists.pop()  # bullets after numbers need a list of their own
        if not open_lists or open_lists[-1].level < item.level:
            siblings = open_lists[-1].items[-1].lists if open_lists else top_lists
            expected_level = open_lists[-1].level + 1 if open_lists else 0
            new = HtmlList(
                level=item.level,
                ordered=item.ordered,
                start=1 if number is None else number,
                indent_pt=(item.level - expected_level) * INDENT_PT,
            )
            siblings.append(new)
            open_lists.append(new)
        open_lists[-1].items.append(HtmlItem(item))
    return top_lists
