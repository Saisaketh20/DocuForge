"""Small helpers for reading Word's XML."""

import re
from collections.abc import Iterable, Iterator

from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement

# Word stores newer content twice: the first child is the new form, the second a fallback.
ALTERNATE_CONTENT = "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent"

IGNORED = {
    qn(tag)
    for tag in (
        "w:pPr",
        "w:rPr",
        "w:sectPr",
        "w:del",  # tracked deletion
        "w:moveFrom",  # the old place of moved text
    )
}


def content(parent: BaseOxmlElement) -> Iterator[BaseOxmlElement]:
    """The children that can hold visible content."""
    if parent.tag == ALTERNATE_CONTENT:
        yield from parent[:1]
        return
    for child in parent.iterchildren("*"):
        if child.tag not in IGNORED:
            yield child


def content_with_tag(parent: BaseOxmlElement, tag: str) -> Iterator[BaseOxmlElement]:
    """The nearest elements with this tag, also inside wrappers such as content controls."""
    for child in content(parent):
        if child.tag == qn(tag):
            yield child
        else:
            yield from content_with_tag(child, tag)


def children(elements: Iterable[BaseOxmlElement], tag: str) -> list[BaseOxmlElement]:
    return [child for element in elements for child in element.findall(qn(tag))]


def first_value(
    sources: Iterable[BaseOxmlElement], tag: str, attribute: str = "w:val"
) -> str | None:
    """The attribute from the first source that sets it."""
    for setting in children(sources, tag):
        value = setting.get(qn(attribute))
        if value is not None:
            return value
    return None


def is_on(sources: Iterable[BaseOxmlElement], tag: str) -> bool:
    """An on/off setting. `<w:b/>` alone means on, `<w:b w:val="0"/>` means off."""
    settings = children(sources, tag)
    return bool(settings) and settings[0].get(qn("w:val"), "1") not in ("0", "false", "off")


def to_int(value: str | None, default: int) -> int:
    """A whole number from the file, or the default if it is missing or makes no sense."""
    return int(value) if value and re.fullmatch(r"[0-9]{1,6}", value) else default
