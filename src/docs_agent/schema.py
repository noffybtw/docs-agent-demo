"""The contract record: a strict model for a finished record and a partial one for model answers.

`RentalAgreement` is what gets rendered and signed: every field present, every constraint held.
`Draft` is what one model answer may hold: the same field names, each one optional, only the JSON
types and the date shape checked; the business rules live in checks.py and run in code.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

ID_PATTERN = r"^TEST-ID-[0-9]{4}$"
TEXT_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9 .,&'()/+-]*$"
EMAIL_PATTERN = r"^[a-z0-9][a-z0-9._-]*@example\.(?:com|org|net)$"
DATE_SHAPE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
MAX_AMOUNT = Decimal("100000")
MAX_TEXT = {"equipment": 120}  # every other text field: 80
CENT = Decimal("0.01")

FIELDS = (
    "contract_id",
    "lessor_name",
    "lessor_id",
    "lessee_name",
    "lessee_id",
    "contact_name",
    "contact_email",
    "equipment",
    "quantity",
    "start_date",
    "end_date",
    "total_eur",
    "deposit_eur",
)
LABELS = {
    "contract_id": "contract reference (TEST-ID-0000 format)",
    "lessor_name": "lessor company",
    "lessor_id": "lessor registration id",
    "lessee_name": "lessee company",
    "lessee_id": "lessee registration id",
    "contact_name": "lessee contact person",
    "contact_email": "contact e-mail",
    "equipment": "equipment",
    "quantity": "quantity",
    "start_date": "start date",
    "end_date": "end date",
    "total_eur": "total rent in EUR",
    "deposit_eur": "deposit in EUR",
}

# the label each field has in the documents (the round-trip check looks for "label value")
DOC_LABELS = {
    "contract_id": "Agreement reference",
    "lessor_name": "Lessor",
    "lessor_id": "Lessor registration id",
    "lessee_name": "Lessee",
    "lessee_id": "Lessee registration id",
    "contact_name": "Lessee contact",
    "contact_email": "Contact e-mail",
    "equipment": "Equipment",
    "quantity": "Quantity",
    "start_date": "Start date",
    "end_date": "End date",
    "total_eur": "Total rent (EUR)",
    "deposit_eur": "Deposit (EUR)",
}

Id = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
Text = Annotated[str, StringConstraints(pattern=TEXT_PATTERN, min_length=2, max_length=80)]
LongText = Annotated[str, StringConstraints(pattern=TEXT_PATTERN, min_length=2, max_length=120)]
Email = Annotated[str, StringConstraints(pattern=EMAIL_PATTERN, max_length=80)]


def has_two_decimals_at_most(value: Decimal) -> bool:
    return value == value.quantize(CENT)


class RentalAgreement(BaseModel):
    """A complete equipment rental agreement; only a record of this type is rendered."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_id: Id
    lessor_name: Text
    lessor_id: Id
    lessee_name: Text
    lessee_id: Id
    contact_name: Text
    contact_email: Email
    equipment: LongText
    quantity: int = Field(ge=1, le=999, strict=True)
    start_date: dt.date
    end_date: dt.date
    total_eur: Decimal = Field(gt=0, lt=MAX_AMOUNT)
    deposit_eur: Decimal = Field(gt=0, lt=MAX_AMOUNT)
    currency: str = Field(default="EUR", pattern=r"^EUR$")

    @field_validator("total_eur", "deposit_eur")
    @classmethod
    def _cents(cls, v: Decimal) -> Decimal:
        if not has_two_decimals_at_most(v):
            raise ValueError("an amount has at most two decimals")
        return v.quantize(CENT)

    @model_validator(mode="after")
    def _rules(self) -> RentalAgreement:
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be after start_date")
        if self.deposit_eur > self.total_eur:
            raise ValueError("deposit_eur must not be above total_eur")
        if self.lessor_id == self.lessee_id:
            raise ValueError("lessor and lessee need different registration ids")
        return self


def _iso_date(v: Any) -> Any:
    if v is None or isinstance(v, dt.date):
        return v
    if not isinstance(v, str) or not DATE_SHAPE.match(v):
        raise ValueError("a date is a string in the form YYYY-MM-DD")
    return dt.date.fromisoformat(v)


def _amount(v: Any) -> Any:
    if v is None:
        return v
    if isinstance(v, bool) or not isinstance(v, int | float | str | Decimal):
        raise ValueError("an amount is a number or a decimal string")
    try:
        return Decimal(str(v))
    except ArithmeticError:
        raise ValueError("an amount is a number or a decimal string") from None


class Draft(BaseModel):
    """One model answer: every field may be null (not in the request); no unknown keys."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contract_id: str | None = None
    lessor_name: str | None = None
    lessor_id: str | None = None
    lessee_name: str | None = None
    lessee_id: str | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    equipment: str | None = None
    quantity: int | None = Field(default=None, strict=True)
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    total_eur: Decimal | None = None
    deposit_eur: Decimal | None = None

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def _dates(cls, v: Any) -> Any:
        return _iso_date(v)

    @field_validator("total_eur", "deposit_eur", mode="before")
    @classmethod
    def _amounts(cls, v: Any) -> Any:
        return _amount(v)

    @field_validator(
        "contract_id",
        "lessor_name",
        "lessor_id",
        "lessee_name",
        "lessee_id",
        "contact_name",
        "contact_email",
        "equipment",
    )
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = " ".join(v.split())
        return v or None

    def known(self) -> dict[str, Any]:
        return {k: v for k, v in self.model_dump().items() if v is not None}


def to_json_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """JSON-safe copy (dates as ISO strings, amounts as strings) for FSM data and the store."""
    out = {}
    for k, v in fields.items():
        if isinstance(v, dt.date):
            out[k] = v.isoformat()
        elif isinstance(v, Decimal):
            out[k] = str(v)
        else:
            out[k] = v
    return out


def from_json_fields(data: dict[str, Any]) -> dict[str, Any]:
    return Draft.model_validate(data).known()


def display_values(rec: RentalAgreement) -> dict[str, str]:
    """The text each field takes in the DOCX, the PDF and the round-trip check (one formatter)."""
    out = {}
    for name in FIELDS:
        v = getattr(rec, name)
        if isinstance(v, Decimal):
            out[name] = f"{v:,.2f}"
        elif isinstance(v, dt.date):
            out[name] = v.isoformat()
        else:
            out[name] = str(v)
    return out
