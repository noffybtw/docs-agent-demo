"""Business checks in code. The model only proposes field values; every rule here decides alone.

Two kinds of checks:
- field rules: id format, e-mail domain, text charset, dates in order, amounts positive with at
  most two decimals, deposit not above the total;
- a check against the request text itself: the amounts the request names are found by a regex,
  so a request that names two different totals (or two deposits) is never resolved by the model
  picking one, and a model amount that the text does not contain is not taken either.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from .schema import (
    EMAIL_PATTERN,
    FIELDS,
    ID_PATTERN,
    LABELS,
    MAX_AMOUNT,
    MAX_TEXT,
    TEXT_PATTERN,
    has_two_decimals_at_most,
)

MONEY = re.compile(
    r"(?:(?:EUR|€)\s?(?P<a>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?))"
    r"|(?:(?P<b>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)\s?(?:EUR\b|€|euros?\b))",
    re.I,
)
ROLE_WORDS = re.compile(
    r"\b(deposit|security|total|rent|rental fee|price|sum|fee|cost|amount)\b", re.I
)
SENTENCE_END = re.compile(r"[.;!?\n](?:\s|$)")
DEPOSIT_AFTER = re.compile(r"\s*(?:security\s+)?deposit\b", re.I)
TEXT_FIELDS = ("lessor_name", "lessee_name", "contact_name", "equipment")
ID_FIELDS = ("contract_id", "lessor_id", "lessee_id")


@dataclass(frozen=True)
class Issue:
    field: str
    code: str
    message: str


@dataclass
class AmountScan:
    totals: set[Decimal] = field(default_factory=set)
    deposits: set[Decimal] = field(default_factory=set)


def _decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None


def scan_amounts(text: str) -> AmountScan:
    """Every EUR amount in the text, as a total or a deposit: "deposit" right after the amount
    ("a 200 EUR deposit"), else the nearest role word before it in the same sentence (no role
    word: a total)."""
    scan = AmountScan()
    for m in MONEY.finditer(text):
        value = _decimal(m.group("a") or m.group("b"))
        if value is None:
            continue
        start = 0
        for end in SENTENCE_END.finditer(text, 0, m.start()):
            start = end.end()
        roles = ROLE_WORDS.findall(text, start, m.start())
        is_deposit = DEPOSIT_AFTER.match(text, m.end()) is not None or (
            bool(roles) and roles[-1].lower() in ("deposit", "security")
        )
        (scan.deposits if is_deposit else scan.totals).add(value.quantize(Decimal("0.01")))
    return scan


def fmt_amount(v: Decimal) -> str:
    return f"{v:,.2f} EUR"


def ambiguity_issues(text: str, fields: dict[str, Any]) -> tuple[list[Issue], dict[str, Any]]:
    """Issues for amounts the request text makes ambiguous, and the fields with those amounts
    removed. Runs on the text of one message against the values the model read from it."""
    scan = scan_amounts(text)
    issues: list[Issue] = []
    out = dict(fields)
    for name, found in (("total_eur", scan.totals), ("deposit_eur", scan.deposits)):
        label = LABELS[name]
        if len(found) > 1:
            listed = " and ".join(fmt_amount(v) for v in sorted(found))
            issues.append(
                Issue(
                    name,
                    "two_sums",
                    f"The request names two different sums for the {label} "
                    f"({listed}). Which one is right?",
                )
            )
            out.pop(name, None)
        elif fields.get(name) is not None and fields[name] not in found:
            where = "is not the sum written in" if found else "is not written in"
            issues.append(
                Issue(
                    name,
                    "not_in_text",
                    f"The {label} I read ({fmt_amount(fields[name])}) "
                    f"{where} the request. Please send the sum again.",
                )
            )
            out.pop(name, None)
    return issues, out


def field_issues(fields: dict[str, Any]) -> tuple[list[Issue], dict[str, Any]]:
    """Rule violations of the known fields; the fields that broke a rule are removed so the
    user is asked for them again."""
    issues: list[Issue] = []
    out = dict(fields)

    def bad(name: str, code: str, message: str, *drop: str) -> None:
        issues.append(Issue(name, code, message))
        for d in drop or (name,):
            out.pop(d, None)

    for name in ID_FIELDS:
        v = fields.get(name)
        if v is not None and not re.match(ID_PATTERN, v):
            bad(name, "id_format", f"The {LABELS[name]} {v!r} is not in the TEST-ID-0000 format.")
    for name in TEXT_FIELDS:
        v = fields.get(name)
        if v is not None and (
            not re.match(TEXT_PATTERN, v) or not 2 <= len(v) <= MAX_TEXT.get(name, 80)
        ):
            bad(
                name,
                "text_format",
                f"The {LABELS[name]} has characters I cannot put in the contract.",
            )
    v = fields.get("contact_email")
    if v is not None and not re.match(EMAIL_PATTERN, v):
        bad(
            "contact_email",
            "email_domain",
            "The contact e-mail must be an address on example.com, example.org or example.net.",
        )
    q = fields.get("quantity")
    if q is not None and not 1 <= q <= 999:
        bad("quantity", "quantity_range", "The quantity must be between one and 999.")
    for name in ("total_eur", "deposit_eur"):
        a = fields.get(name)
        if a is None:
            continue
        if a <= 0:
            bad(name, "amount_positive", f"The {LABELS[name]} must be above zero.")
        elif not has_two_decimals_at_most(a):
            bad(name, "amount_cents", f"The {LABELS[name]} has more than two decimals.")
        elif a >= MAX_AMOUNT:
            bad(name, "amount_limit", f"The {LABELS[name]} must be under 100,000.00 EUR.")
    start, end = out.get("start_date"), out.get("end_date")
    if isinstance(start, dt.date) and isinstance(end, dt.date) and end <= start:
        bad(
            "end_date",
            "date_order",
            f"The end date ({end.isoformat()}) is not after the start date ({start.isoformat()}). "
            "Please send both dates again.",
            "start_date",
            "end_date",
        )
    total, deposit = out.get("total_eur"), out.get("deposit_eur")
    if total is not None and deposit is not None and deposit > total:
        bad(
            "deposit_eur",
            "deposit_above_total",
            f"The deposit ({fmt_amount(deposit)}) is above the total ({fmt_amount(total)}). "
            "Please send both sums again.",
            "total_eur",
            "deposit_eur",
        )
    a, b = out.get("lessor_id"), out.get("lessee_id")
    if a is not None and a == b:
        bad(
            "lessee_id",
            "same_ids",
            "The lessor and the lessee have the same registration id.",
            "lessor_id",
            "lessee_id",
        )
    return issues, out


def missing(fields: dict[str, Any]) -> list[str]:
    return [f for f in FIELDS if fields.get(f) is None]
