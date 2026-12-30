"""What every renderer accepts and returns."""

from collections.abc import Mapping
from typing import Protocol

from docuforge.core.ir import Document


class Renderer(Protocol):
    def render(self, document: Document, images: Mapping[str, bytes]) -> bytes:
        """Write a normalized document as a file. `images` holds the bytes by Image.key.

        Raises RenderError if the file cannot be made.
        """
        ...
