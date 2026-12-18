"""Webhook receiver for the signing service: verify, then apply once.

Signature: HMAC-SHA256 over `<timestamp>.<raw body>` with the shared signing secret, sent as
`X-Esign-Signature: v1=<hex>` with `X-Esign-Timestamp: <unix seconds>`. The receiver
- reads the secret only from the environment (DOCS_AGENT_WEBHOOK_SECRET), at request time;
- rejects a timestamp outside the tolerance window (replay of an old delivery) with 401;
- compares signatures in constant time (`hmac.compare_digest`) and answers 401 on a mismatch;
- applies the event through the store, which is idempotent by event id (a known event id with
  another envelope or kind is 409 and changes nothing).
Nothing about the secret goes into a log line, an error text or the database.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from .store import Contract, Store

SECRET_ENV = "DOCS_AGENT_WEBHOOK_SECRET"
SIGNATURE_HEADER = "X-Esign-Signature"
TIMESTAMP_HEADER = "X-Esign-Timestamp"
TOLERANCE_S = 300
MAX_TS_DIGITS = 12
log = logging.getLogger("docs_agent.webhook")


class SecretMissing(RuntimeError):
    pass


def load_secret() -> bytes:
    value = os.environ.get(SECRET_ENV, "")
    if not value:
        raise SecretMissing(f"{SECRET_ENV} is not set")
    return value.encode()


def sign(secret: bytes, timestamp: int | str, body: bytes) -> str:
    """`timestamp` is signed as written: the receiver passes the header text exactly as sent."""
    mac = hmac.new(secret, str(timestamp).encode() + b"." + body, hashlib.sha256)
    return "v1=" + mac.hexdigest()


def signed_headers(secret: bytes, timestamp: int, body: bytes) -> dict[str, str]:
    return {
        SIGNATURE_HEADER: sign(secret, timestamp, body),
        TIMESTAMP_HEADER: str(timestamp),
        "Content-Type": "application/json",
    }


def verify(secret: bytes, headers, body: bytes, now: float) -> str | None:
    """None when the delivery is authentic and fresh, else the reason (no secret in it)."""
    raw_ts = headers.get(TIMESTAMP_HEADER, "")
    given = headers.get(SIGNATURE_HEADER, "")
    # ASCII digits only (str.isdigit also takes "²"), and short: int() of a huge value fails
    if not (raw_ts.isascii() and raw_ts.isdigit() and len(raw_ts) <= MAX_TS_DIGITS) or not given:
        return "missing or malformed signature headers"
    if abs(now - int(raw_ts)) > TOLERANCE_S:
        return "timestamp outside the tolerance window"
    expected = sign(secret, raw_ts, body)
    if not hmac.compare_digest(expected.encode(), given.encode()):
        return "signature does not match"
    return None


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str
    kind: str
    envelope_id: str
    contract_id: str


Notify = Callable[[Contract, str], Awaitable[None]]


async def _no_notify(contract: Contract, kind: str) -> None:
    return None


def create_app(store: Store, clock: Callable[[], float] = time.time, notify: Notify = _no_notify):
    app = FastAPI(title="docs-agent webhook", docs_url=None, redoc_url=None, openapi_url=None)

    @app.post("/webhooks/esign")
    async def receive(request: Request):
        body = await request.body()
        try:
            secret = load_secret()
        except SecretMissing:
            log.error("webhook rejected: signing secret is not configured")
            return JSONResponse({"detail": "webhook is not configured"}, status_code=500)
        reason = verify(secret, request.headers, body, clock())
        if reason is not None:
            log.warning("webhook rejected: %s", reason)
            return JSONResponse({"detail": "invalid signature"}, status_code=401)
        try:
            event = Event.model_validate_json(body)
        except ValidationError:
            log.warning("webhook rejected: body is not an event")
            return JSONResponse({"detail": "body is not an event"}, status_code=422)
        owner = store.by_envelope(event.envelope_id)
        if owner is not None and owner.contract_id != event.contract_id:
            log.warning("webhook rejected: envelope and contract do not match")
            return JSONResponse({"detail": "envelope and contract do not match"}, status_code=422)
        done = store.apply_event(event.event_id, event.envelope_id, event.kind)
        log.info("webhook event %s for %s: %s", event.event_id, event.contract_id, done.result)
        if done.result == "applied":
            await notify(done.contract, event.kind)
            return {"result": "applied", "status": done.contract.status}
        if done.result == "duplicate":
            return {"result": "duplicate"}
        if done.result == "not_allowed":
            return JSONResponse({"detail": "state change not allowed"}, status_code=409)
        if done.result == "event_id_conflict":
            log.warning("webhook rejected: event id already used for another event")
            return JSONResponse({"detail": "event id already used"}, status_code=409)
        return JSONResponse({"detail": done.result.replace("_", " ")}, status_code=422)

    return app
