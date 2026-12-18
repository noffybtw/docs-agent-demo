from __future__ import annotations

import datetime as dt
import string
from decimal import Decimal

import docx
import pytest
from conftest import ROOT
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from docs_agent import render_docx, render_pdf, roundtrip
from docs_agent.schema import FIELDS, RentalAgreement


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    return render_docx.build_template(tmp_path_factory.mktemp("tpl") / "t.docx")


def test_template_has_every_field_and_one_run_per_placeholder(template):
    assert render_docx.placeholders(template) == set(FIELDS)
    doc = docx.Document(str(template))
    for p in doc.paragraphs:
        for run in p.runs:
            assert run.text.count("{{") == run.text.count("}}") <= 1


def test_docx_fill_leaves_no_placeholder_and_fixed_properties(template, gold, tmp_path):
    out = render_docx.fill(gold, template, tmp_path / "a.docx")
    text = render_docx.read_text(out)
    assert "{{" not in text and gold.contract_id in text and "12,500" not in text
    props = docx.Document(str(out)).core_properties
    assert props.author == "docs-agent-demo" and props.created.year == 2026


def test_fill_refuses_a_placeholder_split_across_runs(gold, tmp_path):
    doc = docx.Document()
    p = doc.add_paragraph()
    p.add_run("{{contract")
    p.add_run("_id}}")
    doc.save(str(tmp_path / "split.docx"))
    with pytest.raises(ValueError, match="not one whole run"):
        render_docx.fill(gold, tmp_path / "split.docx", tmp_path / "out.docx")


def test_pdf_text_holds_every_field_next_to_its_label(gold, tmp_path):
    pdf = render_pdf.render(gold, tmp_path / "a.pdf")
    assert roundtrip.missing_values(gold, render_pdf.read_text(pdf)) == []


def test_html_values_are_escaped_so_markup_is_shown_as_text(gold):
    rec = gold.model_construct(**{**gold.model_dump(), "lessee_name": "<b>Bold</b> & Co"})
    page = render_pdf.build_html(rec)
    assert "&lt;b&gt;Bold&lt;/b&gt; &amp; Co" in page and "<b>Bold</b>" not in page


def test_round_trip_holds_for_every_eval_record(requests, template, tmp_path):
    for req in requests:
        rec = req.gold_record()
        d = render_docx.fill(rec, template, tmp_path / req.id / "a.docx")
        p = render_pdf.render(rec, tmp_path / req.id / "a.pdf")
        assert roundtrip.check(rec, d, p).ok, req.id


def test_round_trip_names_a_field_that_is_not_in_the_text(gold):
    text = "\n".join(f"{k} x" for k in FIELDS)
    assert roundtrip.missing_values(gold, text) == list(FIELDS)
    good = roundtrip.normalise("Equipment Scissor lift, 12 m platform")
    assert good in roundtrip.normalise("Equipment\nScissor   lift, 12 m\nplatform")


def test_round_trip_needs_each_value_next_to_its_own_label(gold):
    rows = roundtrip.display_values(gold)
    text = "\n".join(f"{roundtrip.DOC_LABELS[k]}\n{v}" for k, v in rows.items())
    assert roundtrip.missing_values(gold, text) == []
    swapped = (
        text.replace(f"Lessor\n{gold.lessor_name}", "Lessor\nSWAP")
        .replace(f"Lessee\n{gold.lessee_name}", f"Lessee\n{gold.lessor_name}")
        .replace("Lessor\nSWAP", f"Lessor\n{gold.lessee_name}")
    )
    assert roundtrip.missing_values(gold, swapped) == ["lessor_name", "lessee_name"]


def test_round_trip_reads_pdf_ligatures_as_letters():
    assert roundtrip.normalise("LED ﬂoodlight") == "LED floodlight"


def test_sample_page_svg_is_pinned_and_has_no_long_digit_runs(requests, tmp_path):
    import re

    pdf = render_pdf.render(requests[0].gold_record(), tmp_path / "a.pdf")
    svg = render_pdf.page_svg(pdf)
    committed = ROOT / "docs" / "sample-page.svg"
    assert svg == committed.read_text(encoding="utf-8")
    assert not re.search(r"\d{9,}", svg)


CHARS = string.ascii_letters + string.digits + " .,&'()/+-"


def safe_text(max_len: int):
    """Valid text values from very short to the longest the schema allows."""
    return (
        st.text(alphabet=CHARS, min_size=1, max_size=max_len - 1)
        .map(lambda s: "A" + " ".join(s.split()))
        .filter(lambda s: 2 <= len(s) <= max_len)
    )


SAFE = safe_text(80)
LONG = safe_text(120)
IDS = st.integers(0, 9999).map(lambda n: f"TEST-ID-{n:04d}")
CENTS = st.integers(1, 9_999_999).map(lambda c: Decimal(c) / 100)


@st.composite
def records(draw):
    start = draw(st.dates(dt.date(2026, 1, 1), dt.date(2030, 12, 31)))
    total = draw(CENTS)
    lessor, lessee = draw(st.lists(IDS, min_size=2, max_size=2, unique=True))
    local = draw(
        st.text(alphabet=string.ascii_lowercase + string.digits + "._-", min_size=1, max_size=20)
    )
    return RentalAgreement(
        contract_id=draw(IDS),
        lessor_name=draw(SAFE),
        lessor_id=lessor,
        lessee_name=draw(SAFE),
        lessee_id=lessee,
        contact_name=draw(SAFE),
        contact_email=f"a{local}@example.net",
        equipment=draw(LONG),
        quantity=draw(st.integers(1, 999)),
        start_date=start,
        end_date=start + dt.timedelta(days=draw(st.integers(1, 400))),
        total_eur=total,
        deposit_eur=min(total, draw(CENTS)),
    )


LONGEST = RentalAgreement(
    contract_id="TEST-ID-9999",
    lessor_name="L" * 80,
    lessor_id="TEST-ID-0000",
    lessee_name="Lessee & Sons (North/East) " + "x" * 53,
    lessee_id="TEST-ID-0001",
    contact_name="C" * 80,
    contact_email="a" + "b" * 66 + "@example.org",
    equipment="E" * 120,
    quantity=999,
    start_date=dt.date(2026, 1, 1),
    end_date=dt.date(2030, 12, 31),
    total_eur=Decimal("99999.99"),
    deposit_eur=Decimal("99999.99"),
)


@settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(rec=records())
@example(rec=LONGEST)
def test_any_valid_record_survives_the_round_trip_of_both_files(rec, template, tmp_path):
    d = render_docx.fill(rec, template, tmp_path / "h.docx")
    p = render_pdf.render(rec, tmp_path / "h.pdf")
    rt = roundtrip.check(rec, d, p)
    assert rt.docx_missing == [] and rt.pdf_missing == []


def _with(gold, **changes):
    return RentalAgreement.model_validate({**gold.model_dump(), **changes})


@pytest.mark.parametrize(
    "changes",
    [
        {"lessor_name": "A" * 80},
        {"lessor_name": ("Wrenfold-Construction-" * 4)[:80].rstrip("-")},
        {"lessor_name": ("Wrenfold/Construction/" * 4)[:80].rstrip("/")},
        {"contact_name": "B" * 80},
        {"contact_email": "a" * 68 + "@example.com"},
        {"contact_email": ("ada.wrenley." * 6)[:67] + "x@example.com"},
        {"equipment": "X" * 120},
        {"equipment": ("Scissor,lift,12,m,platform," * 5)[:119] + "x"},
        {
            "lessor_name": "A" * 80,
            "lessee_name": "C" * 80,
            "contact_name": "B" * 80,
            "contact_email": "a" * 68 + "@example.com",
            "equipment": "X" * 120,
        },
    ],
)
def test_long_tokens_without_spaces_survive_the_pdf_read_back(gold, template, tmp_path, changes):
    rec = _with(gold, **changes)
    d = render_docx.fill(rec, template, tmp_path / "a.docx")
    p = render_pdf.render(rec, tmp_path / "a.pdf")
    assert roundtrip.check(rec, d, p).ok


def test_a_value_that_is_only_a_prefix_of_the_rendered_one_is_not_found(gold, template, tmp_path):
    rendered = _with(gold, quantity=12, lessor_name=gold.lessor_name + " Group")
    d = render_docx.fill(rendered, template, tmp_path / "a.docx")
    p = render_pdf.render(rendered, tmp_path / "a.pdf")
    rt = roundtrip.check(_with(gold, quantity=1), d, p)
    assert not rt.ok
    assert set(rt.docx_missing) == set(rt.pdf_missing) == {"lessor_name", "quantity"}


def test_the_check_reads_the_pdf_itself(gold, template, tmp_path):
    other = _with(gold, contact_name="Tomas Quill", total_eur=gold.total_eur - 1)
    d = render_docx.fill(gold, template, tmp_path / "a.docx")
    p = render_pdf.render(other, tmp_path / "a.pdf")
    rt = roundtrip.check(gold, d, p)
    assert rt.docx_missing == [] and set(rt.pdf_missing) == {"contact_name", "total_eur"}
    render_pdf.render(gold, p)  # overwritten with the right record: the check holds again
    assert roundtrip.check(gold, d, p).ok
