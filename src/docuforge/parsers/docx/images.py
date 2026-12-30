"""Finds the images inside a drawing."""

from dataclasses import dataclass

from docx.opc.part import Part
from docx.oxml.ns import qn
from docx.oxml.xmlchemy import BaseOxmlElement

from docuforge.core.ir import MAX_LENGTH_PT
from docuforge.parsers.common import image_key

EMU_PER_POINT = 12700  # Word measures drawings in "English Metric Units"
OLD_IMAGE = "{urn:schemas-microsoft-com:vml}imagedata"


@dataclass(frozen=True)
class ImageFile:
    key: str
    data: bytes
    width_pt: float | None
    alt: str


def read_images(graphic: BaseOxmlElement, part: Part) -> tuple[list[ImageFile], int]:
    """Return the images in a drawing, and how many things in it could not be read."""
    references = [blip.get(qn("r:embed")) for blip in graphic.iter(qn("a:blip"))]
    references += [image.get(qn("r:id")) for image in graphic.iter(OLD_IMAGE)]
    width = _width(graphic) if len(references) == 1 else None
    properties = next(graphic.iter(qn("wp:docPr")), None)
    alt = "" if properties is None else properties.get("descr", "")

    images: list[ImageFile] = []
    for reference in references:
        data = _load(part, reference)
        key = image_key(data)
        if key is not None:
            images.append(ImageFile(key=key, data=data, width_pt=width, alt=alt))
    unreadable = len(references) - len(images) if references else 1  # a chart or a shape
    return images, unreadable


def _load(part: Part, reference: str | None) -> bytes:
    relationship = part.rels.get(reference)
    if relationship is None or relationship.is_external:
        return b""  # linked images are never downloaded
    return relationship.target_part.blob


def _width(graphic: BaseOxmlElement) -> float | None:
    extent = next(graphic.iter(qn("wp:extent")), None)
    if extent is None:
        return None
    value = extent.get("cx", "")
    points = int(value) / EMU_PER_POINT if value.isdecimal() and len(value) < 12 else 0
    return points if 0 < points <= MAX_LENGTH_PT else None
