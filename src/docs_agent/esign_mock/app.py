"""A mock signing service (FastAPI). It is not a signing provider; it only behaves like one at
the HTTP level: an envelope is created for a document, a signer action completes it, and the
outcome is delivered to the webhook as a signed JSON body.

`deliver(body, headers)` sends one webhook delivery and returns the HTTP status; in tests and in
`simulate` it posts to the webhook app in-process, in `serve` it posts over HTTP. Every delivery
is kept (`app.state.deliveries`), so a test can replay or tamper with a real one.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ..webhook import SecretMissing, load_secret, signed_headers

Deliver = Callable[[bytes, dict[str, str]], int]


class EnvelopeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contract_id: str = Field(pattern=r"^TEST-ID-\d{4}$")
    document_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    signer_email: str = Field(pattern=r"^[a-z0-9._-]+@example\.(?:com|org|net)$")


class CompleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    outcome: str = Field(pattern=r"^(signed|declined)$")


@dataclass
class Envelope:
    envelope_id: str
    contract_id: str
    document_sha256: str
    signer_email: str
    status: str = "sent"


@dataclass
class Delivery:
    body: bytes
    headers: dict[str, str]
    status: int


@dataclass
class MockState:
    envelopes: dict[str, Envelope] = field(default_factory=dict)
    deliveries: list[Delivery] = field(default_factory=list)


def create_app(deliver: Deliver, clock: Callable[[], float] = time.time) -> FastAPI:
    app = FastAPI(title="mock e-sign", docs_url=None, redoc_url=None, openapi_url=None)
    state = MockState()
    app.state.mock = state
    envelope_ids = count(1)
    event_ids = count(1)

    @app.post("/envelopes", status_code=201)
    def create_envelope(body: EnvelopeIn):
        env = Envelope(
            f"ENV-{next(envelope_ids):04d}",
            body.contract_id,
            body.document_sha256,
            body.signer_email,
        )
        state.envelopes[env.envelope_id] = env
        return {"envelope_id": env.envelope_id, "status": env.status}

    @app.get("/envelopes/{envelope_id}")
    def get_envelope(envelope_id: str):
        env = state.envelopes.get(envelope_id)
        if env is None:
            return JSONResponse({"detail": "unknown envelope"}, status_code=404)
        return {
            "envelope_id": env.envelope_id,
            "contract_id": env.contract_id,
            "status": env.status,
        }

    @app.post("/envelopes/{envelope_id}/complete")
    def complete(envelope_id: str, body: CompleteIn):
        """The signer's action: sign or decline, then one webhook delivery."""
        env = state.envelopes.get(envelope_id)
        if env is None:
            return JSONResponse({"detail": "unknown envelope"}, status_code=404)
        if env.status != "sent":
            return JSONResponse({"detail": "envelope is already completed"}, status_code=409)
        try:
            secret = load_secret()
        except SecretMissing:
            return JSONResponse({"detail": "signing service is not configured"}, status_code=500)
        env.status = body.outcome
        event = {
            "event_id": f"EVT-{next(event_ids):04d}",
            "kind": f"envelope.{body.outcome}",
            "envelope_id": env.envelope_id,
            "contract_id": env.contract_id,
        }
        raw = json.dumps(event, sort_keys=True).encode()
        headers = signed_headers(secret, int(clock()), raw)
        status = deliver(raw, headers)
        state.deliveries.append(Delivery(raw, headers, status))
        return {"envelope_id": env.envelope_id, "status": env.status, "webhook_status": status}

    return app


def document_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
