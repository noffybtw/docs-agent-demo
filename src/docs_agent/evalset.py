"""evals/requests.yaml: synthetic requests with gold fields, and the field-level comparison."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from .schema import FIELDS, RentalAgreement, to_json_fields


class EvalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^REQ-\d{2}$")
    text: str = Field(min_length=20)
    gold: dict[str, Any]
    # scripted answers of the fake model for this text (JSON strings); default: the gold record
    fake_answers: list[str] | None = None

    def gold_record(self) -> RentalAgreement:
        return RentalAgreement.model_validate(self.gold)

    def answers(self) -> list[str]:
        if self.fake_answers:
            return self.fake_answers
        return [json.dumps(to_json_fields(self.gold_record().model_dump(exclude={"currency"})))]


def load_requests(path: Path) -> list[EvalRequest]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path}: expected a list of requests")
    items = [EvalRequest.model_validate(x) for x in data]
    ids = [x.id for x in items]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: duplicate request ids")
    return items


def _same(name: str, got: Any, want: Any) -> bool:
    if got is None:
        return False
    if name in ("total_eur", "deposit_eur"):
        return Decimal(str(got)) == Decimal(str(want))
    return str(got) == str(want)


def field_matches(fields: dict[str, Any], gold: RentalAgreement) -> dict[str, bool]:
    """Exact match per field (amounts by value: 2400 equals 2400.00)."""
    got = to_json_fields(fields)
    want = to_json_fields(gold.model_dump())
    return {name: _same(name, got.get(name), want[name]) for name in FIELDS}
