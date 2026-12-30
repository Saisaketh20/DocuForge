"""Builds offer_letter.docx and stores the expected IR of every sample.

Run it only when a change to the result is intended, then read the difference with `git diff`:

    uv run python tests/fixtures/build_samples.py

Every name, company and amount in the samples is invented.
"""

import struct
import zlib
from io import BytesIO
from pathlib import Path

import docx
from docx.document import Document as DocxDocument
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

from docuforge.services.conversion import read_document

FOLDER = Path(__file__).parent
SAMPLES = ("offer_letter.docx", "invoice.html")
LIST_ID = 50


def build_logo() -> bytes:
    """A plain blue rectangle as a PNG file."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        checksum = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + checksum

    width, height = 60, 20
    row = b"\x00" + b"\x1f\x4e\x79" * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def define_clause_list(document: DocxDocument) -> None:
    """A list with numbers on the first level and bullets on the second."""
    numbering = document.part.numbering_part.element
    definition = parse_xml(
        f'<w:abstractNum {nsdecls("w")} w:abstractNumId="{LIST_ID}">'
        '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
        '<w:lvlText w:val="%1."/></w:lvl>'
        '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
        '<w:lvlText w:val="-"/></w:lvl></w:abstractNum>'
    )
    numbering.insert(0, definition)  # Word wants every definition before the first list
    numbering.append(
        parse_xml(
            f'<w:num {nsdecls("w")} w:numId="{LIST_ID}">'
            f'<w:abstractNumId w:val="{LIST_ID}"/></w:num>'
        )
    )


def add_clause(document: DocxDocument, text: str, level: int = 0) -> None:
    properties = document.add_paragraph(text)._p.get_or_add_pPr()
    reference = f'<w:ilvl w:val="{level}"/><w:numId w:val="{LIST_ID}"/>'
    properties.append(parse_xml(f"<w:numPr {nsdecls('w')}>{reference}</w:numPr>"))


def add_page_numbers(paragraph: Paragraph) -> None:
    """Page 1 of 1, with both numbers as the fields that Word itself writes."""
    for text, code in (("Page ", "PAGE"), (" of ", "NUMPAGES")):
        paragraph.add_run(text)
        run = paragraph.add_run()._r
        for xml in (
            '<w:fldChar {ns} w:fldCharType="begin"/>',
            f'<w:instrText {{ns}} xml:space="preserve"> {code} </w:instrText>',
            '<w:fldChar {ns} w:fldCharType="separate"/>',
            "<w:t {ns}>1</w:t>",
            '<w:fldChar {ns} w:fldCharType="end"/>',
        ):
            run.append(parse_xml(xml.format(ns=nsdecls("w"))))


def build_offer_letter() -> DocxDocument:
    document = docx.Document()
    define_clause_list(document)

    section = document.sections[0]
    section.header.paragraphs[0].text = "Nila Textiles Private Limited"
    logo = section.header.add_paragraph()
    logo.add_run().add_picture(BytesIO(build_logo()), width=Pt(90))
    next(logo._p.iter(qn("wp:docPr"))).set("descr", "Nila Textiles logo")
    section.footer.paragraphs[0].text = "Nila Textiles, 14 Example Road, Coimbatore"

    add_page_numbers(section.footer.add_paragraph())

    document.add_heading("Offer of employment", level=1)
    date = document.add_paragraph("5 January 2027")
    date.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    document.add_paragraph("Asha Rao\n12 Sample Street\nPune 411001")
    document.add_paragraph("Dear Asha Rao,")
    offer = document.add_paragraph("We are pleased to offer you the position of ")
    offer.add_run("Quality ").bold = True  # two runs on purpose, as Word often does
    offer.add_run("Engineer").bold = True
    offer.add_run(", starting on ")
    offer.add_run("1 February 2027").bold = True
    offer.add_run(".")

    document.add_heading("Salary", level=2)
    table = document.add_table(rows=4, cols=3)
    rows = [
        ("Part", "Per month", "Per year"),
        ("Basic pay", "INR 40,000", "INR 4,80,000"),
        ("Allowance", "INR 10,000", "INR 1,20,000"),
    ]
    for row, texts in zip(table.rows, rows, strict=False):
        for cell, text in zip(row.cells, texts, strict=True):
            cell.text = text
    table.rows[0]._tr.get_or_add_trPr().append(parse_xml(f"<w:tblHeader {nsdecls('w')}/>"))
    table.cell(3, 0).merge(table.cell(3, 1)).text = "Total"
    table.cell(3, 2).text = "INR 6,00,000"

    document.add_heading("Terms", level=2)
    add_clause(document, "The first six months are a trial period.")
    add_clause(document, "Working hours:")
    add_clause(document, "Monday to Friday", level=1)
    add_clause(document, "9:00 to 17:30", level=1)
    document.add_paragraph("The next clause applies after the trial period.")
    add_clause(document, "The notice period is 60 days.")

    document.add_paragraph("Yours sincerely,\nVikram Example\nHead of People")
    return document


def expected_ir_path(sample: str) -> Path:
    return FOLDER / f"{Path(sample).stem}.ir.json"


def main() -> None:
    build_offer_letter().save(FOLDER / "offer_letter.docx")
    for sample in SAMPLES:
        document = read_document((FOLDER / sample).read_bytes()).document
        expected_ir_path(sample).write_text(
            document.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n"
        )


if __name__ == "__main__":
    main()
