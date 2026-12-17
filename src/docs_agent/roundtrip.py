"""Round-trip check: every field value must be found, next to its label, in the text read back
from each output.

Both sides are normalised the same way: Unicode NFKC (the PDF layout writes typographic
ligatures, so "fl" in "floodlight" comes back as one ligature character) and whitespace runs
to one space (line breaks of the layout are not differences). Nothing else is normalised.
A record that fails for either file is not sent for signing.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import render_docx, render_pdf
from .schema import DOC_LABELS, RentalAgreement, display_values


def normalise(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def missing_values(record: RentalAgreement, text: str) -> list[str]:
    """Field names whose table row ("label value") is not in text."""
    have = normalise(text)
    return [
        k
        for k, v in display_values(record).items()
        if normalise(f"{DOC_LABELS[k]} {v}") not in have
    ]


@dataclass(frozen=True)
class RoundTrip:
    docx_missing: list[str]
    pdf_missing: list[str]

    @property
    def ok(self) -> bool:
        return not self.docx_missing and not self.pdf_missing


def check(record: RentalAgreement, docx_path: Path, pdf_path: Path) -> RoundTrip:
    return RoundTrip(
        missing_values(record, render_docx.read_text(docx_path)),
        missing_values(record, render_pdf.read_text(pdf_path)),
    )
