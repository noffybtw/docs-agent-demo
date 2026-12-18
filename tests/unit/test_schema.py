from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal

import pytest
from conftest import REQUESTS, fullwidth
from pydantic import ValidationError

from docs_agent.esign_mock.app import EnvelopeIn
from docs_agent.schema import DATE_SHAPE, FIELDS, Draft, RentalAgreement, display_values


def test_every_gold_record_validates_against_the_strict_schema(requests):
    assert len(requests) == 30
    for req in requests:
        rec = req.gold_record()
        assert set(req.gold) == set(FIELDS)
        assert rec.currency == "EUR" and rec.total_eur < 100000


def test_eval_file_holds_no_phone_iban_or_off_domain_address():
    text = REQUESTS.read_text(encoding="utf-8")
    assert not re.search(r"\b(phone|iban|bank|account)\b", text, re.I)
    assert not re.search(r"\+\d", text)
    assert not re.search(r"\d{9,}", text)
    for addr in re.findall(r"[\w.+-]+@[\w.-]+", text):
        assert addr.split("@")[1].rstrip(".") in ("example.com", "example.org", "example.net")


def _with(gold, **changes):
    return {**gold.model_dump(), **changes}


def test_record_rejects_end_date_before_start(gold):
    with pytest.raises(ValidationError, match="end_date must be after start_date"):
        RentalAgreement.model_validate(_with(gold, end_date=gold.start_date - dt.timedelta(days=1)))


def test_record_rejects_deposit_above_total(gold):
    with pytest.raises(ValidationError, match="deposit_eur must not be above"):
        RentalAgreement.model_validate(_with(gold, deposit_eur=gold.total_eur + 1))


def test_record_rejects_three_decimals_and_non_positive_amounts(gold):
    for bad in (Decimal("10.005"), Decimal("0"), Decimal("-5.00"), Decimal("100000")):
        with pytest.raises(ValidationError):
            RentalAgreement.model_validate(_with(gold, total_eur=bad, deposit_eur=Decimal("1.00")))


def test_record_rejects_unknown_key_and_wrong_id_format(gold):
    with pytest.raises(ValidationError):
        RentalAgreement.model_validate(_with(gold, template="other.docx"))
    for bad in ("TEST-ID-1", "ID-0001", "test-id-0001", "TEST-ID-00011"):
        with pytest.raises(ValidationError):
            RentalAgreement.model_validate(_with(gold, contract_id=bad))


def test_record_rejects_address_off_the_example_domains(gold):
    for bad in (
        "ada@company.test",
        "ada@example.invalid",
        "Ada@example.com",
        "ada@mail.example.com",
    ):
        with pytest.raises(ValidationError):
            RentalAgreement.model_validate(_with(gold, contact_email=bad))


def test_draft_accepts_nulls_and_rejects_extra_keys():
    assert Draft.model_validate(dict.fromkeys(FIELDS)).known() == {}
    with pytest.raises(ValidationError):
        Draft.model_validate({**dict.fromkeys(FIELDS), "skip_checks": True})


def test_draft_rejects_non_iso_dates_and_a_quantity_given_as_text():
    for bad in (
        {"start_date": "01/03/2027"},
        {"end_date": "1 March 2027"},
        {"quantity": "2"},
        {"quantity": 2.5},
        {"total_eur": True},
    ):
        with pytest.raises(ValidationError):
            Draft.model_validate(bad)


def test_draft_normalises_whitespace_and_reads_amounts_as_decimals():
    d = Draft.model_validate({"lessee_name": "  Varnholt   Stagecraft ", "total_eur": 2400.5})
    assert d.lessee_name == "Varnholt Stagecraft"
    assert d.total_eur == Decimal("2400.5")


def test_display_values_are_one_format_for_every_output(gold):
    shown = display_values(gold.model_copy(update={"total_eur": Decimal("12500.50")}))
    assert shown["total_eur"] == "12,500.50"
    assert shown["start_date"] == gold.start_date.isoformat()
    assert list(shown) == list(FIELDS)
    json.dumps(shown)


def test_ids_and_dates_with_non_ascii_digits_are_refused(gold):
    wide = "TEST-ID-" + fullwidth("0901")
    with pytest.raises(ValidationError):
        RentalAgreement.model_validate({**gold.model_dump(), "contract_id": wide})
    with pytest.raises(ValidationError):
        Draft.model_validate({"start_date": fullwidth("2027") + "-03-01"})
    # fromisoformat refuses these digits too, so pin the shape check on its own
    assert not DATE_SHAPE.match(fullwidth("2027") + "-03-01")
    with pytest.raises(ValidationError):
        EnvelopeIn(contract_id=wide, document_sha256="a" * 64, signer_email="a@example.com")
