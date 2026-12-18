"""PDF: an HTML template filled with escaped values, laid out by PyMuPDF's Story, read back.

No office suite is involved: `pymupdf.Story` places the HTML on A4 pages and
`pymupdf.DocumentWriter` writes the PDF. Values are HTML-escaped, so a field holding markup is
shown as text and cannot change the layout. Long runs without a space get invisible break points
(`breakable`), so no value is cut at the page edge.
"""

from __future__ import annotations

import html
import re
from pathlib import Path
from string import Template

import pymupdf

from .render_docx import CLAUSES
from .schema import DOC_LABELS, FIELDS, RentalAgreement, display_values

TEMPLATES = Path(__file__).parent / "templates"
MARGIN = 50
# a run of more than 30 characters without a space would overflow the value column and be cut at the
# page edge; a zero-width space every 24 characters lets the layout wrap it (invisible, and read
# back as whitespace, which the round trip ignores)
LONG_RUN = re.compile(r"\S{31,}")
BREAK_EVERY = 24
ZWSP = "\u200b"


def breakable(value: str) -> str:
    def split(m: re.Match) -> str:
        run = m.group()
        return ZWSP.join(run[i : i + BREAK_EVERY] for i in range(0, len(run), BREAK_EVERY))

    return LONG_RUN.sub(split, value)


def build_html(record: RentalAgreement) -> str:
    values = {k: html.escape(breakable(v)) for k, v in display_values(record).items()}
    rows = "\n".join(
        f'<tr><td class="label">{html.escape(DOC_LABELS[k])}</td><td>{values[k]}</td></tr>'
        for k in FIELDS
    )
    clauses = "\n".join(f"<p>{html.escape(c)}</p>" for c in CLAUSES)
    page = Template((TEMPLATES / "agreement.html").read_text(encoding="utf-8"))
    return page.substitute(values, rows=rows, clauses=clauses)


def render(record: RentalAgreement, out: Path) -> Path:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    css = (TEMPLATES / "agreement.css").read_text(encoding="utf-8")
    story = pymupdf.Story(html=build_html(record), user_css=css)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (MARGIN, MARGIN, -MARGIN, -MARGIN)
    writer = pymupdf.DocumentWriter(str(out))
    more = 1
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
    writer.close()
    return out


def read_text(path: Path) -> str:
    with pymupdf.open(str(path)) as doc:
        return "\n".join(page.get_text() for page in doc)


NUMBER = re.compile(r"(?<![\w#])-?(?:\d+\.\d*|\.\d+|\d+)")
PATH_NUMBER = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")  # path data: no names in it
NUMERIC_ATTR = re.compile(r'(\s(d|transform|width|height|viewBox|x|y)=")([^"]*)(")')


def _attr(m: re.Match) -> str:
    if m.group(2) == "d":
        body = PATH_NUMBER.sub(lambda n: f" {float(n.group()):.2f}", m.group(3))
    else:
        body = NUMBER.sub(lambda n: f"{float(n.group()):.2f}", m.group(3))
    return m.group(1) + body.strip() + m.group(4)


def page_svg(path: Path, page: int = 0) -> str:
    """One page as SVG with the text drawn as paths. Every coordinate is rewritten with exactly
    two decimals (and a space before each number of path data): stable output, and no digit
    sequence in the committed image that reads like a phone number or a long id."""
    with pymupdf.open(str(path)) as doc:
        svg = doc[page].get_svg_image(text_as_path=1)
    return NUMERIC_ATTR.sub(_attr, svg)
