"""Offline run of the whole chain with no bot token and no network.

`Harness` wires the real pieces together: aiogram Dispatcher + the handlers, a Bot on the
recording fake session, the SQLite store, the mock e-sign app and the webhook app (both FastAPI,
called in-process through TestClient), and a provider (the scripted fake by default). `simulate`
sends every request of evals/requests.yaml through it as a chat, lets the signer sign, and writes
one row per request; `bad_samples` runs the four bad samples of the card and writes a table.
Outputs hold no clock time and no temp path, so a rerun gives the same bytes.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import secrets
import tempfile
import warnings
from pathlib import Path
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Update

from . import webhook
from .bot.fake_session import FakeSession, fake_token
from .bot.handlers import Services, make_notifier, make_router
from .bot.updates import text_update
from .esign_mock import app as esign_app
from .esign_mock.client import ESignClient
from .evalset import EvalRequest, field_matches, load_requests
from .providers import FakeProvider, Provider, ScriptedModel
from .schema import FIELDS, to_json_fields
from .store import SIGNED, Store

SIM_START = dt.datetime(2027, 1, 4, 9, 0, tzinfo=dt.UTC)


def in_process_client(app, base_url: str):
    """An httpx.Client that calls the ASGI app in-process (FastAPI's TestClient)."""
    with warnings.catch_warnings():
        # starlette 1.10 deprecates its TestClient on httpx (it suggests httpx2, not in this stack)
        warnings.filterwarnings("ignore", message="Using `httpx` with `starlette.testclient`")
        from fastapi.testclient import TestClient
    return TestClient(app, base_url=base_url)


class SimClock:
    """Fixed time for the store, the mock and the webhook; tests move it on purpose."""

    def __init__(self, start: dt.datetime = SIM_START):
        self.now = start

    def time(self) -> float:
        return self.now.timestamp()

    def iso(self) -> str:
        return self.now.isoformat(timespec="seconds")

    def advance(self, seconds: float) -> None:
        self.now += dt.timedelta(seconds=seconds)


def ensure_secret() -> str:
    """The signing secret comes from DOCS_AGENT_WEBHOOK_SECRET; an offline run without it gets a
    random value for this process only. Returns how the secret was set (never the value)."""
    if os.environ.get(webhook.SECRET_ENV):
        return "from the environment"
    os.environ[webhook.SECRET_ENV] = secrets.token_hex(32)
    return "random for this run"


class Harness:
    def __init__(
        self,
        workdir: Path,
        provider: Provider,
        clock: SimClock | None = None,
        max_rounds: int = 2,
    ):
        self.workdir = Path(workdir)
        self.clock = clock or SimClock()
        self.store = Store(self.workdir / "agent.db", now=self.clock.iso)
        self.session = FakeSession()
        self.bot = Bot(fake_token(), session=self.session)
        self.webhook_app = webhook.create_app(
            self.store, clock=self.clock.time, notify=make_notifier(self.bot)
        )
        self.webhook_http = in_process_client(self.webhook_app, "http://webhook.test")
        self.forward = True
        self.esign_app = esign_app.create_app(self.deliver, clock=self.clock.time)
        self.esign_http = in_process_client(self.esign_app, "http://esign.test")
        self.esign = ESignClient(self.esign_http)
        self.provider = provider
        self.services = Services(provider, self.store, self.esign, self.workdir, max_rounds)
        self.dp = Dispatcher(storage=MemoryStorage())
        self.dp.include_router(make_router())
        self.dp["services"] = self.services
        self.update_id = 0

    def deliver(self, body: bytes, headers: dict[str, str]) -> int:
        """The mock's webhook delivery: posted to the webhook app, or only kept (forward off)."""
        if not self.forward:
            return 0
        return self.post_webhook(body, headers).status_code

    def post_webhook(self, body: bytes, headers: dict[str, str]):
        return self.webhook_http.post("/webhooks/esign", content=body, headers=headers)

    async def send(self, chat_id: int, text: str) -> None:
        self.update_id += 1
        # a private chat: the chat id and the user id are the same number
        raw = text_update(self.update_id, chat_id, chat_id, text, date=int(self.clock.time()))
        update = Update.model_validate(raw, context={"bot": self.bot})
        await self.dp.feed_update(self.bot, update)

    async def sign(self, envelope_id: str, outcome: str = "signed") -> dict:
        return await asyncio.to_thread(self.esign.complete, envelope_id, outcome)

    def deliveries(self) -> list:
        return self.esign_app.state.mock.deliveries


def scripted_provider(requests: list[EvalRequest]) -> FakeProvider:
    return FakeProvider(ScriptedModel((r.text, r.answers()) for r in requests))


async def _run_one(h: Harness, req: EvalRequest, chat_id: int) -> dict[str, Any]:
    before_calls = len(h.services.extractions)
    await h.send(chat_id, req.text)
    contract = h.store.get(req.gold["contract_id"])
    signed = False
    if contract is not None and contract.envelope_id:
        await h.sign(contract.envelope_id)
        contract = h.store.get(req.gold["contract_id"])
        signed = contract.status == SIGNED
    runs = h.services.extractions[before_calls:]
    if contract is not None:
        fields = contract.fields
    elif runs and runs[-1].draft is not None:
        fields = to_json_fields(runs[-1].draft.known())
    else:
        fields = {}
    matches = field_matches(fields, req.gold_record())
    return {
        "id": req.id,
        "outcome": "signed" if signed else (contract.status if contract else "not drafted"),
        "fields_correct": sum(matches.values()),
        "fields_total": len(FIELDS),
        "wrong_fields": sorted(k for k, ok in matches.items() if not ok),
        "extraction_calls": sum(r.calls for r in runs),
        "repaired": any(r.repaired for r in runs),
        "bot_messages": len(h.session.sent(chat_id=chat_id)),
        "documents_sent": len(h.session.sent("sendDocument", chat_id)),
    }


def summarise(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    return {
        "requests": n,
        "signed": sum(r["outcome"] == "signed" for r in rows),
        "fields_correct": sum(r["fields_correct"] for r in rows),
        "fields_total": sum(r["fields_total"] for r in rows),
        "requests_fully_correct": sum(r["fields_correct"] == r["fields_total"] for r in rows),
        "requests_repaired": sum(r["repaired"] for r in rows),
        "extraction_calls": sum(r["extraction_calls"] for r in rows),
        "documents_sent": sum(r["documents_sent"] for r in rows),
    }


def summary_md(summary: dict[str, Any], provider: str) -> str:
    lines = [f"# simulate (provider: {provider})", "", "| metric | value |", "|---|---|"]
    lines += [f"| {k} | {v} |" for k, v in summary.items()]
    return "\n".join(lines) + "\n"


async def _simulate(requests: list[EvalRequest], provider: Provider, workdir: Path) -> list[dict]:
    h = Harness(workdir, provider)
    rows = []
    for i, req in enumerate(requests):
        rows.append(await _run_one(h, req, 4001 + i))
    return rows


def simulate(
    requests_path: Path, out: Path, provider: Provider | None = None, workdir: Path | None = None
) -> dict[str, Any]:
    requests = load_requests(requests_path)
    provider = provider or scripted_provider(requests)
    workdir = Path(workdir or tempfile.mkdtemp(prefix="docs-agent-sim-"))
    rows = asyncio.run(_simulate(requests, provider, workdir))
    summary = summarise(rows)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "simulate.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8"
    )
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (out / "summary.md").write_text(summary_md(summary, provider.name), encoding="utf-8")
    return summary


# ---- the four bad samples of the card, through the same handlers and apps ----

BASE = {
    "contract_id": "TEST-ID-0901",
    "lessor_name": "Brackwater Plant Hire",
    "lessor_id": "TEST-ID-0911",
    "lessee_name": "Varnholt Stagecraft",
    "lessee_id": "TEST-ID-0921",
    "contact_name": "Ada Wrenley",
    "contact_email": "ada.wrenley@example.com",
    "equipment": "Scissor lift, 12 m platform",
    "quantity": 2,
    "start_date": "2027-03-01",
    "end_date": "2027-03-31",
    "total_eur": "4800.00",
    "deposit_eur": "900.00",
}
BASE_TEXT = (
    "Please draft agreement TEST-ID-0901: Brackwater Plant Hire (TEST-ID-0911) rents 2 units of "
    "Scissor lift, 12 m platform to Varnholt Stagecraft (TEST-ID-0921) from 2027-03-01 to "
    "2027-03-31. Total rent 4,800.00 EUR, deposit 900.00 EUR. Contact: Ada Wrenley, "
    "ada.wrenley@example.com."
)
END_BEFORE_START_TEXT = BASE_TEXT.replace(
    "from 2027-03-01 to 2027-03-31", "from 2027-03-31 to 2027-03-01"
)
DATES_REPLY = "Sorry, the dates are 2027-03-01 to 2027-03-31."
TWO_SUMS_TEXT = BASE_TEXT.replace(
    "Total rent 4,800.00 EUR", "Total rent 4,800.00 EUR, or maybe 5,200.00 EUR"
)


def answer(**changes: Any) -> str:
    return json.dumps({**BASE, **changes})


def _new_harness(script: list[tuple[str, list[str]]], workdir: Path) -> Harness:
    return Harness(workdir, FakeProvider(ScriptedModel(script)))


async def bad_end_before_start(workdir: Path) -> dict[str, Any]:
    """(1) the model returns an end date before the start date: rejected, the user is asked."""
    h = _new_harness(
        [
            (END_BEFORE_START_TEXT, [answer(start_date="2027-03-31", end_date="2027-03-01")]),
            (
                DATES_REPLY,
                [
                    json.dumps(
                        {
                            **dict.fromkeys(FIELDS),
                            "start_date": "2027-03-01",
                            "end_date": "2027-03-31",
                        }
                    )
                ],
            ),
        ],
        workdir,
    )
    await h.send(5001, END_BEFORE_START_TEXT)
    asked = h.session.texts(5001)[-1]
    drafted_after_first = h.store.get("TEST-ID-0901") is not None
    await h.send(5001, DATES_REPLY)
    after = h.store.get("TEST-ID-0901")
    ok = (
        "not after the start date" in asked
        and not drafted_after_first
        and after is not None
        and after.fields["end_date"] == "2027-03-31"
    )
    return {
        "sample": "1 end date before start date",
        "expected": "rejected, user asked again, no contract until fixed",
        "observed": f"asked={'not after the start date' in asked}, drafted after first message="
        f"{drafted_after_first}, after the reply: {after.status if after else 'none'}",
        "passed": ok,
    }


async def _sent_contract(workdir: Path) -> tuple[Harness, str]:
    h = _new_harness([(BASE_TEXT, [answer()])], workdir)
    await h.send(5002, BASE_TEXT)
    return h, h.store.get("TEST-ID-0901").envelope_id


async def bad_wrong_signature(workdir: Path) -> dict[str, Any]:
    """(2) a webhook with a valid body and a wrong signature: 401, no state change."""
    h, envelope = await _sent_contract(workdir)
    h.forward = False
    await h.sign(envelope)
    genuine = h.deliveries()[-1]
    before = (h.store.get("TEST-ID-0901").status, len(h.store.transitions()), len(h.session.calls))
    forged = dict(genuine.headers)
    sig = forged[webhook.SIGNATURE_HEADER]
    forged[webhook.SIGNATURE_HEADER] = sig[:-1] + ("0" if sig[-1] != "0" else "1")
    r1 = h.post_webhook(genuine.body, forged)
    other = webhook.signed_headers(b"another-key", int(h.clock.time()), genuine.body)
    r2 = h.post_webhook(genuine.body, other)
    after = (h.store.get("TEST-ID-0901").status, len(h.store.transitions()), len(h.session.calls))
    r3 = h.post_webhook(genuine.body, genuine.headers)
    ok = (
        r1.status_code == 401
        and r2.status_code == 401
        and before == after
        and r3.status_code == 200
    )
    return {
        "sample": "2 valid body, wrong signature",
        "expected": "401, no state change",
        "observed": f"wrong signature {r1.status_code}, wrong key {r2.status_code}, state "
        f"{after[0]} unchanged={before == after}; the genuine delivery then {r3.status_code}",
        "passed": ok,
    }


async def bad_duplicate_delivery(workdir: Path) -> dict[str, Any]:
    """(3) the same webhook delivered twice: one state change."""
    h, envelope = await _sent_contract(workdir)
    await h.sign(envelope)
    first = h.deliveries()[-1]
    again = h.post_webhook(first.body, first.headers)
    signed_changes = [t for t in h.store.transitions("TEST-ID-0901") if t["to_status"] == SIGNED]
    notices = [t for t in h.session.texts(5002) if "was signed" in t]
    ok = (
        first.status == 200
        and again.status_code == 200
        and again.json().get("result") == "duplicate"
        and len(signed_changes) == 1
        and len(notices) == 1
    )
    return {
        "sample": "3 same webhook twice",
        "expected": "one state change",
        "observed": f"first {first.status}, second {again.status_code} "
        f"{again.json().get('result', again.json().get('detail'))}, state changes to signed: "
        f"{len(signed_changes)}, signed notices: {len(notices)}",
        "passed": ok,
    }


async def bad_two_sums(workdir: Path) -> dict[str, Any]:
    """(4) a request that names two different sums: the agent asks, never picks one."""
    h = _new_harness([(TWO_SUMS_TEXT, [answer(total_eur="4800.00")])], workdir)
    await h.send(5004, TWO_SUMS_TEXT)
    asked = h.session.texts(5004)[-1]
    drafted = h.store.get("TEST-ID-0901") is not None
    ok = "two different sums" in asked and "4,800.00 EUR and 5,200.00 EUR" in asked and not drafted
    return {
        "sample": "4 two different sums",
        "expected": "the agent asks, does not pick one",
        "observed": f"asked about both sums={'4,800.00 EUR and 5,200.00 EUR' in asked}, "
        f"drafted={drafted}",
        "passed": ok,
    }


BAD_SAMPLES = (bad_end_before_start, bad_wrong_signature, bad_duplicate_delivery, bad_two_sums)


def bad_samples(out: Path, workdir: Path | None = None) -> list[dict[str, Any]]:
    root = Path(workdir or tempfile.mkdtemp(prefix="docs-agent-bad-"))
    rows = [asyncio.run(fn(root / fn.__name__)) for fn in BAD_SAMPLES]
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    lines = ["| sample | expected | observed | result |", "|---|---|---|---|"]
    lines += [
        f"| {r['sample']} | {r['expected']} | {r['observed']} | "
        f"{'PASS' if r['passed'] else 'FAIL'} |"
        for r in rows
    ]
    (out / "bad-samples.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "bad-samples.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8"
    )
    return rows
