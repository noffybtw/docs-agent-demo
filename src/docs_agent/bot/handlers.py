"""aiogram handlers: a free-text request becomes a checked, rendered and signed agreement.

Order for every message: extraction (LLM, at most one repair call) -> amount check against the
message text -> merge with what earlier messages gave -> field rules -> missing fields. Anything
open is asked back, at most `max_rounds` times; then the chat stops with one message. A complete
record is rendered to DOCX and PDF, both are read back, and only when every field is found in
both does the PDF go to the signing service. The model decides none of these steps.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, Message
from pydantic import ValidationError

from .. import checks, render_docx, render_pdf, roundtrip
from ..esign_mock.client import ESignClient, SigningFailed
from ..extract import Extraction, extract
from ..providers import Provider, ProviderError
from ..schema import LABELS, RentalAgreement, from_json_fields, to_json_fields
from ..store import Contract, ContractExists, Store
from .states import ContractFlow

log = logging.getLogger("docs_agent.bot")

GREETING = (
    "Send me an equipment rental request in plain words: both companies with their registration "
    "ids, the lessee's contact and e-mail, the equipment and quantity, the dates, the total rent "
    "and the deposit in EUR, and the agreement reference. I draft the agreement, check it and "
    "send it for e-signature."
)
UNKNOWN_REFERENCE = "I know no agreement with that reference in this chat."
STOPPED = (
    "I still cannot draft the agreement: {open}. Nothing was drafted or sent. "
    "Please send a new request with all details."
)


@dataclass
class Services:
    provider: Provider
    store: Store
    esign: ESignClient
    workdir: Path
    max_rounds: int = 2
    extractions: list[Extraction] = field(default_factory=list)

    def template(self) -> Path:
        path = self.workdir / render_docx.TEMPLATE_NAME
        if not path.is_file():
            render_docx.build_template(path)
        return path


@dataclass
class Step:
    """What one message leads to: ask again, stop, refuse or a finished record."""

    kind: str  # ask | stop | ready | unavailable
    text: str
    fields: dict[str, Any]
    rounds: int
    record: RentalAgreement | None = None


def _open_items(issues: list[checks.Issue], fields: dict[str, Any]) -> tuple[list[str], list[str]]:
    flagged = {i.field for i in issues}
    problems = [i.message for i in issues]
    missing = [LABELS[f] for f in checks.missing(fields) if f not in flagged]
    return problems, missing


def evaluate(
    services: Services, fields: dict[str, Any], rounds: int, text: str, item: str = ""
) -> Step:
    """One message of a chat, without any Telegram object (the handlers and tests call this)."""
    try:
        got = extract(services.provider, text, item)
    except ProviderError as exc:
        log.warning("extraction failed: %s", exc)
        return Step(
            "unavailable",
            "The extraction service is not available right now; "
            "nothing was drafted. Please try again later.",
            fields,
            rounds,
        )
    services.extractions.append(got)
    issues: list[checks.Issue] = []
    if got.draft is None:
        issues.append(
            checks.Issue("answer", "unreadable", "I could not read the request reliably.")
        )
        new: dict[str, Any] = {}
    else:
        amount_issues, new = checks.ambiguity_issues(text, got.draft.known())
        issues += amount_issues
    fields = {**fields, **new}
    rule_issues, fields = checks.field_issues(fields)
    issues += rule_issues
    if not issues and not checks.missing(fields):
        try:
            record = RentalAgreement.model_validate(fields)
        except ValidationError as exc:
            issues.append(
                checks.Issue(
                    "record", "invalid", f"The record is not valid: {exc.error_count()} problem(s)."
                )
            )
        else:
            return Step("ready", "", fields, rounds, record)
    problems, missing = _open_items(issues, fields)
    if rounds >= services.max_rounds:
        open_text = "; ".join(problems + ([f"missing {', '.join(missing)}"] if missing else []))
        return Step("stop", STOPPED.format(open=open_text.rstrip(".")), {}, rounds)
    lines = ["To draft the agreement I need a bit more:"]
    lines += [f"- {p}" for p in problems]
    if missing:
        lines.append(f"- Missing: {', '.join(missing)}.")
    lines.append(
        f"Please reply with these details (question {rounds + 1} of {services.max_rounds})."
    )
    return Step("ask", "\n".join(lines), fields, rounds + 1)


@dataclass
class Finished:
    ok: bool
    text: str
    contract: Contract | None = None
    docx: Path | None = None
    pdf: Path | None = None


def finish(services: Services, record: RentalAgreement, chat_id: int) -> Finished:
    """Store, render, read back, and send for signature only when the round trip holds. A
    reference of this chat that is still drafted (a failed check or signing step) is drafted
    again; another chat's reference gets the same answer as /status gives for it."""
    fields = to_json_fields(record.model_dump())
    try:
        services.store.create(record.contract_id, chat_id, fields)
    except ContractExists:
        existing = services.store.get(record.contract_id)
        if existing is None or existing.chat_id != chat_id:
            return Finished(False, UNKNOWN_REFERENCE)
        try:
            services.store.redraft(record.contract_id, chat_id, fields)
        except ContractExists:
            return Finished(
                False, f"Agreement {record.contract_id} already exists; nothing was sent."
            )
    out = services.workdir / "contracts" / record.contract_id
    docx_path = render_docx.fill(record, services.template(), out / "agreement.docx")
    pdf_path = render_pdf.render(record, out / "agreement.pdf")
    rt = roundtrip.check(record, docx_path, pdf_path)
    if not rt.ok:
        lost = sorted(set(rt.docx_missing) | set(rt.pdf_missing))
        log.error("round trip failed for %s: %s", record.contract_id, lost)
        return Finished(
            False,
            f"Agreement {record.contract_id} failed the output check "
            f"({', '.join(LABELS[f] for f in lost)} not found in the files); "
            "it was not sent for signing.",
            services.store.get(record.contract_id),
        )
    try:
        envelope = services.esign.send_for_signature(
            record.contract_id, pdf_path, record.contact_email
        )
    except SigningFailed as exc:
        return Finished(
            False,
            f"Agreement {record.contract_id} is drafted but the signing "
            f"service failed ({exc}); it was not sent.",
            services.store.get(record.contract_id),
            docx_path,
            pdf_path,
        )
    contract = services.store.mark_sent(record.contract_id, envelope)
    return Finished(
        True,
        f"Agreement {record.contract_id} was sent for e-signature to "
        f"{record.contact_email} (envelope {envelope}).",
        contract,
        docx_path,
        pdf_path,
    )


async def on_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(GREETING)


async def on_cancel(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Cancelled. Nothing was drafted.")


async def on_status(message: Message, command: CommandObject, services: Services) -> None:
    contract = services.store.get((command.args or "").strip())
    if contract is None or contract.chat_id != message.chat.id:
        await message.answer(UNKNOWN_REFERENCE)
        return
    await message.answer(f"Agreement {contract.contract_id}: {contract.status.replace('_', ' ')}.")


async def on_text(message: Message, state: FSMContext, services: Services) -> None:
    collecting = await state.get_state() == ContractFlow.collecting.state
    data = await state.get_data() if collecting else {}
    fields = from_json_fields(data.get("fields", {}))
    rounds = int(data.get("rounds", 0))
    step = await asyncio.to_thread(
        evaluate, services, fields, rounds, message.text, str(message.message_id)
    )
    if step.kind == "unavailable":
        await message.answer(step.text)
        return
    if step.kind == "ask":
        await state.set_state(ContractFlow.collecting)
        await state.set_data({"fields": to_json_fields(step.fields), "rounds": step.rounds})
        await message.answer(step.text)
        return
    await state.clear()
    if step.kind == "stop":
        await message.answer(step.text)
        return
    done = await asyncio.to_thread(finish, services, step.record, message.chat.id)
    if done.ok:
        for path in (done.docx, done.pdf):
            name = f"{step.record.contract_id}{path.suffix}"
            await message.answer_document(BufferedInputFile(path.read_bytes(), filename=name))
    await message.answer(done.text)


def make_router() -> Router:
    """A new router per dispatcher (aiogram attaches a router to one parent only)."""
    router = Router(name="contracts")
    router.message.register(on_start, CommandStart())
    router.message.register(on_cancel, Command("cancel"))
    router.message.register(on_status, Command("status"))
    router.message.register(on_text, F.text)
    return router


def make_notifier(bot: Bot):
    """The webhook's callback: tell the chat that owns the agreement what the signer did."""

    async def notify(contract: Contract, kind: str) -> None:
        word = "signed" if kind == "envelope.signed" else "declined"
        await bot.send_message(
            contract.chat_id, f"Agreement {contract.contract_id} was {word} by the lessee."
        )

    return notify
