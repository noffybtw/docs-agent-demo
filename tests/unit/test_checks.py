from __future__ import annotations

import datetime as dt
from decimal import Decimal

from conftest import fullwidth

from docs_agent import checks
from docs_agent.schema import FIELDS


def test_amount_scan_finds_exactly_the_gold_total_and_deposit_in_every_eval_text(requests):
    for req in requests:
        scan = checks.scan_amounts(req.text)
        rec = req.gold_record()
        assert scan.totals == {rec.total_eur}, req.id
        assert scan.deposits == {rec.deposit_eur}, req.id


def test_deposit_word_right_after_the_amount_makes_it_a_deposit():
    scan = checks.scan_amounts("We agreed on EUR 1721.50 for the period plus a €258.00 deposit.")
    assert scan.totals == {Decimal("1721.50")} and scan.deposits == {Decimal("258.00")}


def test_two_different_totals_are_asked_about_and_the_model_value_is_dropped():
    text = "Total rent 4,800.00 EUR, or maybe 5,200.00 EUR. Deposit 900 EUR."
    issues, fields = checks.ambiguity_issues(text, {"total_eur": Decimal("4800.00")})
    assert [i.code for i in issues] == ["two_sums"]
    assert "4,800.00 EUR and 5,200.00 EUR" in issues[0].message
    assert "total_eur" not in fields


def test_the_same_sum_written_twice_is_not_ambiguous():
    issues, fields = checks.ambiguity_issues(
        "Total 1,250.00 EUR (that is EUR 1250 in all).", {"total_eur": Decimal("1250")}
    )
    assert issues == [] and fields["total_eur"] == Decimal("1250")


def test_a_model_amount_that_the_text_does_not_hold_is_rejected():
    issues, fields = checks.ambiguity_issues("Total 900 EUR.", {"total_eur": Decimal("990")})
    assert [i.code for i in issues] == ["not_in_text"] and "total_eur" not in fields
    issues, fields = checks.ambiguity_issues("The dates are fine.", {"deposit_eur": Decimal("50")})
    assert [i.code for i in issues] == ["not_in_text"] and "deposit_eur" not in fields


def test_end_date_not_after_start_drops_both_dates():
    start = dt.date(2027, 3, 31)
    for end in (dt.date(2027, 3, 1), start):
        issues, fields = checks.field_issues({"start_date": start, "end_date": end})
        assert [i.code for i in issues] == ["date_order"]
        assert "start_date" not in fields and "end_date" not in fields


def test_deposit_above_total_drops_both_sums():
    issues, fields = checks.field_issues(
        {"total_eur": Decimal("100"), "deposit_eur": Decimal("150")}
    )
    assert [i.code for i in issues] == ["deposit_above_total"]
    assert "total_eur" not in fields and "deposit_eur" not in fields


def test_amounts_must_be_positive_with_two_decimals_and_under_the_limit():
    codes = []
    for v in (Decimal("0"), Decimal("-3"), Decimal("10.001"), Decimal("100000.00")):
        issues, _ = checks.field_issues({"total_eur": v})
        codes.append(issues[0].code)
    assert codes == ["amount_positive", "amount_positive", "amount_cents", "amount_limit"]


def test_ids_must_be_in_the_fake_format_and_differ():
    issues, fields = checks.field_issues(
        {"contract_id": "C-17", "lessor_id": "TEST-ID-0101", "lessee_id": "TEST-ID-0101"}
    )
    assert {i.code for i in issues} == {"id_format", "same_ids"}
    assert not {"contract_id", "lessor_id", "lessee_id"} & set(fields)


def test_contact_address_must_be_on_an_example_domain():
    issues, _ = checks.field_issues({"contact_email": "ada.wrenley@corp.test"})
    assert [i.code for i in issues] == ["email_domain"]


def test_text_fields_refuse_markup_and_control_characters():
    for bad in ("<b>Lessee</b>", "Line\x0bfeed", "{{contract_id}}"):
        issues, _ = checks.field_issues({"lessee_name": bad})
        assert [i.code for i in issues] == ["text_format"], bad


def test_missing_lists_fields_in_schema_order():
    assert checks.missing({"contract_id": "TEST-ID-0001", "quantity": 2})[:2] == [
        "lessor_name",
        "lessor_id",
    ]
    assert len(checks.missing({})) == len(FIELDS)


def test_a_sum_written_with_the_euro_sign_after_the_number_is_read():
    for text, want in (
        ("Total rent 4800 €, deposit 900 €.", ({Decimal("4800.00")}, {Decimal("900.00")})),
        ("Total rent 4800€.", ({Decimal("4800.00")}, set())),
        ("Total 4,800.00 EUR, or maybe 5200 €.", ({Decimal("4800.00"), Decimal("5200.00")}, set())),
    ):
        scan = checks.scan_amounts(text)
        assert (scan.totals, scan.deposits) == want, text


def test_two_different_deposits_are_asked_about_and_the_model_value_is_dropped():
    text = "Total rent 4,800.00 EUR, deposit 900.00 EUR or a deposit of 950.00 EUR."
    issues, fields = checks.ambiguity_issues(
        text, {"total_eur": Decimal("4800.00"), "deposit_eur": Decimal("900.00")}
    )
    assert [(i.field, i.code) for i in issues] == [("deposit_eur", "two_sums")]
    assert "deposit_eur" not in fields and fields["total_eur"] == Decimal("4800.00")


def test_ids_with_non_ascii_digits_are_refused():
    wide = "TEST-ID-" + fullwidth("0911")
    issues, fields = checks.field_issues({"lessor_id": "TEST-ID-0911", "lessee_id": wide})
    assert [i.code for i in issues] == ["id_format"] and "lessee_id" not in fields
    issues, _ = checks.field_issues({"contract_id": "TEST-ID-" + fullwidth("0901")})
    assert [i.code for i in issues] == ["id_format"]
