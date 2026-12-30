"""The `docuforge` command."""

import argparse
import sys
from collections.abc import Iterator, Sequence
from pathlib import Path

from docuforge.core.ir import (
    Block,
    Document,
    Heading,
    Image,
    ListBlock,
    PageBreak,
    Paragraph,
    Table,
    TextBlock,
)
from docuforge.errors import DocuForgeError
from docuforge.services.conversion import read_document


def main(arguments: Sequence[str] | None = None) -> int:
    """Run a command and return its exit code: 0 for success, 1 for failure."""
    # The Windows console can use an old encoding that has no rupee sign.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")

    options = _build_parser().parse_args(arguments)
    try:
        result = read_document(options.file.read_bytes())
    except OSError as error:
        print(f"error: cannot open the file: {error.strerror}", file=sys.stderr)
        return 1
    except DocuForgeError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    if options.json:
        print(result.document.model_dump_json(indent=2))
    else:
        print("\n".join(outline(result.document)))
    # Warnings go to the error stream, so that --json output stays valid JSON.
    for warning in result.warnings:
        print(f"warning: {warning.code} x{warning.count}", file=sys.stderr)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="docuforge")
    commands = parser.add_subparsers(required=True)
    inspect = commands.add_parser("inspect", help="show the Document IR of a DOCX or HTML file")
    inspect.add_argument("file", type=Path)
    inspect.add_argument("--json", action="store_true", help="print the complete IR as JSON")
    return parser


def outline(document: Document) -> Iterator[str]:
    """A short readable form of the IR: one line for each piece of text."""
    sections = {"HEADER": document.header, "BODY": document.body, "FOOTER": document.footer}
    for title, blocks in sections.items():
        if blocks:
            yield title
        for block in blocks:
            yield from _describe(block)


def _describe(block: Block) -> Iterator[str]:
    match block:
        case Heading():
            yield _text_line(block, f"heading {block.level}")
        case Paragraph():
            yield _text_line(block, "paragraph")
        case ListBlock():
            yield _line(block.id, "list", f"starts at {block.start}")
            for item in block.items:
                kind = "number" if item.ordered else "bullet"
                yield _text_line(item, f"{kind}, level {item.level}")
        case Table():
            yield _line(block.id, "table", f"{len(block.rows)} rows")
            for cell in (cell for row in block.rows for cell in row):
                merged = cell.colspan > 1 or cell.rowspan > 1
                size = f", {cell.colspan} wide, {cell.rowspan} high" if merged else ""
                yield _text_line(cell, f"cell{size}")
        case Image():
            yield _line(block.id, "image", block.alt)
        case PageBreak():
            yield _line(block.id, "page break", "")


def _text_line(part: TextBlock, kind: str) -> str:
    live = ", ".join(
        f"{number.kind} page = {part.text[number.start : number.end]}"
        for number in part.page_numbers
    )
    return _line(part.id, f"{kind} ({live})" if live else kind, part.text)


def _line(block_id: str, kind: str, text: str) -> str:
    label = f"  [{block_id}] {kind}"
    return f"{label}: {text}".replace("\n", " / ") if text else label
