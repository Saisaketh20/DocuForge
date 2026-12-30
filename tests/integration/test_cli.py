"""Tests for the `docuforge inspect` command and for recognising file types."""

from pathlib import Path

import pytest

from docuforge.cli import main
from docuforge.core.ir import Document
from docuforge.errors import InvalidFileError
from docuforge.parsers.detect import parser_for
from docuforge.parsers.docx import DocxParser
from docuforge.parsers.html import HtmlParser

FIXTURES = Path(__file__).parent.parent / "fixtures"


def test_outline(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", str(FIXTURES / "invoice.html")]) == 0

    output = capsys.readouterr()
    assert "[b1] heading 1: Tax Invoice" in output.out
    assert "[b3] paragraph: Bill to: / Meera Traders / 8 Placeholder Lane" in output.out
    assert "cell, 3 wide, 1 high: Total" in output.out
    assert "₹4,012.00" in output.out
    assert "Use one of these methods:\n" in output.out  # the text is shown unchanged
    assert output.err == "warning: link_address x1\n"


def test_outline_shows_page_numbers(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", str(FIXTURES / "offer_letter.docx")]) == 0

    assert "paragraph (current page = 1, total page = 1): Page 1 of 1" in capsys.readouterr().out


def test_json_output_is_a_valid_document(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["inspect", "--json", str(FIXTURES / "offer_letter.docx")]) == 0

    document = Document.model_validate_json(capsys.readouterr().out)
    assert len(document.body) > 5


@pytest.mark.parametrize(
    ("content", "message"),
    [(None, "cannot open"), (b"%PDF-1.7", "not supported yet"), (b"plain", "not supported")],
)
def test_problem_gives_one_clear_line(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes | None, message: str
) -> None:
    file = tmp_path / "letter.docx"  # the extension must not matter
    if content is not None:
        file.write_bytes(content)

    assert main(["inspect", str(file)]) == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.startswith("error: ") and output.err.count("\n") == 1
    assert message in output.err


@pytest.mark.parametrize(
    ("data", "parser"),
    [
        (b"PK\x03\x04...", DocxParser),
        (b"<!DOCTYPE html><p>x</p>", HtmlParser),
        (b"\xef\xbb\xbf  <p>x</p>", HtmlParser),
        ("<p>x</p>".encode("utf-16"), HtmlParser),
    ],
)
def test_type_is_recognised_by_content(data: bytes, parser: type) -> None:
    assert isinstance(parser_for(data), parser)


@pytest.mark.parametrize("data", [b"", b"1 < 2", b"\x89PNG\r\n\x1a\n\x00\x00<a", b"GIF89a\x00<b>"])
def test_other_types_are_refused(data: bytes) -> None:
    with pytest.raises(InvalidFileError, match="not supported"):
        parser_for(data)
