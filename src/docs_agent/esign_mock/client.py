"""Client of the signing API, used by the bot. Any httpx.Client works: a real one against
`serve`, or a FastAPI TestClient that runs the mock app in-process."""

from __future__ import annotations

from pathlib import Path

import httpx

from .app import document_hash


class SigningFailed(RuntimeError):
    pass


class ESignClient:
    def __init__(self, http: httpx.Client):
        self.http = http

    def send_for_signature(self, contract_id: str, pdf: Path, signer_email: str) -> str:
        body = {
            "contract_id": contract_id,
            "document_sha256": document_hash(Path(pdf).read_bytes()),
            "signer_email": signer_email,
        }
        try:
            resp = self.http.post("/envelopes", json=body)
        except httpx.HTTPError as exc:
            raise SigningFailed(f"signing service unreachable: {type(exc).__name__}") from None
        if resp.status_code != 201:
            raise SigningFailed(f"signing service answered HTTP {resp.status_code}")
        return resp.json()["envelope_id"]

    def complete(self, envelope_id: str, outcome: str = "signed") -> dict:
        resp = self.http.post(f"/envelopes/{envelope_id}/complete", json={"outcome": outcome})
        if resp.status_code != 200:
            raise SigningFailed(f"signing service answered HTTP {resp.status_code}")
        return resp.json()
