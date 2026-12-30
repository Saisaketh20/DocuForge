"""Reads the sample files from start to end. This is the "done when" check of step 1.1."""

from pathlib import Path

import pytest

from docuforge.core.ir import Document, ListBlock, PageNumber, Table, text_parts
from docuforge.parsers.base import ParseResult, WarningCode
from docuforge.renderers.html import HtmlRenderer
from docuforge.services.conversion import read_document

FIXTURES = Path(__file__).parent.parent / "fixtures"
GOLDEN = Path(__file__).parent.parent.parent / "evals" / "golden"
SAMPLES = [
    FIXTURES / "offer_letter.docx",
    FIXTURES / "invoice.html",
    *sorted(GOLDEN.glob("*.docx")),
]


def read(sample: str) -> ParseResult:
    return read_document((FIXTURES / sample).read_bytes())


def all_texts(document: Document) -> list[str]:
    return [part.text for block in document.blocks() for part in text_parts(block)]


@pytest.mark.parametrize("sample", ["offer_letter.docx", "invoice.html"])
def test_sample_gives_the_stored_ir(sample: str) -> None:
    stored = (FIXTURES / sample).with_suffix(".ir.json").read_text(encoding="utf-8")

    document = read(sample).document

    # Compared as text, so that a failure shows the lines that changed.
    assert document.model_dump_json(indent=2) + "\n" == stored
    assert Document.model_validate_json(stored) == document


@pytest.mark.parametrize("path", SAMPLES, ids=lambda path: path.name)
def test_no_text_is_lost_in_html(path: Path) -> None:
    original = read_document(path.read_bytes())

    page = HtmlRenderer().render(original.document, original.images)

    assert all_texts(read_document(page).document) == all_texts(original.document)


# A stored result could be wrong from the start, so the important facts are checked by hand.


def test_offer_letter() -> None:
    result = read("offer_letter.docx")
    texts = all_texts(result.document)
    lists = [block for block in result.document.body if isinstance(block, ListBlock)]
    (table,) = [block for block in result.document.body if isinstance(block, Table)]

    assert texts[0] == "Nila Textiles Private Limited"
    assert texts[-2:] == ["Nila Textiles, 14 Example Road, Coimbatore", "Page 1 of 1"]
    assert result.document.footer[-1].page_numbers == (
        PageNumber(start=5, end=6, kind="current"),
        PageNumber(start=10, end=11, kind="total"),
    )
    assert "Asha Rao\n12 Sample Street\nPune 411001" in texts
    assert "We are pleased to offer you the position of Quality Engineer, " in " ".join(texts)
    assert [block.start for block in lists] == [1, 3]
    assert [item.level for item in lists[0].items] == [0, 0, 1, 1]
    assert table.header_rows == 1
    assert [(cell.text, cell.colspan) for cell in table.rows[3]] == [
        ("Total", 2),
        ("INR 6,00,000", 1),
    ]
    assert len(result.images) == 1
    assert result.warnings == ()


def test_invoice() -> None:
    result = read("invoice.html")
    texts = all_texts(result.document)
    (table,) = [block for block in result.document.body if isinstance(block, Table)]

    assert texts[:2] == ["Tax Invoice", "Invoice number: INV-2027-014\nDate: 15 January 2027"]
    assert [cell.text for cell in table.rows[-1]] == ["Total", "₹4,012.00"]
    assert table.rows[-1][0].colspan == 3
    assert not any("never reach" in text for text in texts)
    assert [(warning.code, warning.count) for warning in result.warnings] == [
        (WarningCode.LINK_ADDRESS, 1)
    ]
