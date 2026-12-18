"""Round-trip check: every field value must be found, next to its label, in what is read back
from each output.

DOCX: the table is read cell by cell and each row must be exactly `label | value`.
PDF: the layout breaks long tokens and lines anywhere, so the text read back is compared with all
whitespace removed on both sides, after Unicode NFKC (the PDF layout writes typographic ligatures,
so "fl" in "floodlight" comes back as one ligature character). Each "label value" must be followed
by the next row's label (or the end of the table), so a value that is only a prefix of the
rendered one ("1" for "12") is not found. A record that fails for either file is not sent.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import render_docx, render_pdf
from .schema import DOC_LABELS, FIELDS, RentalAgreement, display_values

TABLE_END = "Terms"  # the heading right after the table in both templates


def normalise(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def squeeze(text: str) -> str:
    """All whitespace removed (and the zero-width break points of the PDF layout)."""
    return "".join(unicodedata.normalize("NFKC", text).replace("\u200b", "").split())


def missing_values(record: RentalAgreement, text: str) -> list[str]:
    """Field names whose table row ("label value", then the next label) is not in text."""
    have = squeeze(text)
    values = display_values(record)
    out = []
    for i, k in enumerate(FIELDS):
        row = squeeze(f"{DOC_LABELS[k]} {values[k]}")
        nxt = squeeze(DOC_LABELS[FIELDS[i + 1]] if i + 1 < len(FIELDS) else TABLE_END)
        if row + nxt not in have and not (i + 1 == len(FIELDS) and have.endswith(row)):
            out.append(k)
    return out


def docx_missing(record: RentalAgreement, docx_path: Path) -> list[str]:
    """Field names whose DOCX table row is not exactly (label, value)."""
    rows = render_docx.read_table(docx_path)
    values = display_values(record)
    return [k for k in FIELDS if rows.count((DOC_LABELS[k], values[k])) != 1]


@dataclass(frozen=True)
class RoundTrip:
    docx_missing: list[str]
    pdf_missing: list[str]

    @property
    def ok(self) -> bool:
        return not self.docx_missing and not self.pdf_missing


def check(record: RentalAgreement, docx_path: Path, pdf_path: Path) -> RoundTrip:
    return RoundTrip(
        docx_missing(record, docx_path),
        missing_values(record, render_pdf.read_text(pdf_path)),
    )
