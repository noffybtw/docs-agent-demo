from __future__ import annotations

import asyncio
import hmac
import json
import logging

import pytest
from conftest import fake_secret

from docs_agent import webhook
from docs_agent.simulate import SimClock, in_process_client
from docs_agent.store import SENT, SIGNED, Store

NOW = SimClock().time()


class Env:
    def __init__(self, tmp_path, now=NOW):
        self.clock = {"t": now}
        self.store = Store(tmp_path / "w.db", now=lambda: "2027-01-04T09:00:00+00:00")
        self.store.create("TEST-ID-0001", 4101, {"contract_id": "TEST-ID-0001"})
        self.store.mark_sent("TEST-ID-0001", "ENV-0001")
        self.notified = []

        async def notify(contract, kind):
            self.notified.append((contract.contract_id, kind))

        self.app = webhook.create_app(self.store, clock=lambda: self.clock["t"], notify=notify)
        self.http = in_process_client(self.app, "http://webhook.test")

    def post(self, body: bytes, headers: dict):
        return self.http.post("/webhooks/esign", content=body, headers=headers)


def event(**changes) -> bytes:
    data = {
        "event_id": "EVT-0001",
        "kind": "envelope.signed",
        "envelope_id": "ENV-0001",
        "contract_id": "TEST-ID-0001",
        **changes,
    }
    return json.dumps(data, sort_keys=True).encode()


def signed(body: bytes, ts: float = NOW, secret: str | None = None) -> dict:
    return webhook.signed_headers((secret or fake_secret()).encode(), int(ts), body)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_a_signed_fresh_delivery_is_applied_and_the_chat_is_told(env):
    r = env.post(event(), signed(event()))
    assert r.status_code == 200 and r.json() == {"result": "applied", "status": SIGNED}
    assert env.notified == [("TEST-ID-0001", "envelope.signed")]


def test_a_delivery_signed_with_another_key_is_401_and_changes_nothing(env):
    before = env.store.dump()
    r = env.post(event(), signed(event(), secret="a-different-signing-value"))
    assert r.status_code == 401 and env.store.dump() == before and env.notified == []


def test_an_old_timestamp_is_401_even_with_a_correct_signature(env):
    body = event()
    headers = signed(body, ts=NOW)
    env.clock["t"] = NOW + webhook.TOLERANCE_S + 1
    assert env.post(body, headers).status_code == 401
    env.clock["t"] = NOW + webhook.TOLERANCE_S
    assert env.post(body, headers).status_code == 200


def test_a_timestamp_from_the_future_is_401(env):
    body = event()
    assert env.post(body, signed(body, ts=NOW + webhook.TOLERANCE_S + 1)).status_code == 401
    assert env.store.get("TEST-ID-0001").status == SENT


def test_a_changed_body_or_a_changed_timestamp_breaks_the_signature(env):
    headers = signed(event())
    assert env.post(event(kind="envelope.declined"), headers).status_code == 401
    moved = {**headers, webhook.TIMESTAMP_HEADER: str(int(NOW) - 1)}
    assert env.post(event(), moved).status_code == 401
    assert env.store.get("TEST-ID-0001").status == SENT


def test_missing_or_malformed_headers_are_401(env):
    body = event()
    good = signed(body)
    for headers in (
        {},
        {webhook.SIGNATURE_HEADER: good[webhook.SIGNATURE_HEADER]},
        {**good, webhook.TIMESTAMP_HEADER: "soon"},
    ):
        assert env.post(body, headers).status_code == 401
    assert env.store.get("TEST-ID-0001").status == SENT


def test_signatures_are_compared_in_constant_time(env, monkeypatch):
    seen = []
    real = hmac.compare_digest

    def spy(a, b):
        seen.append((type(a), type(b)))
        return real(a, b)

    monkeypatch.setattr(webhook.hmac, "compare_digest", spy)
    env.post(event(), signed(event()))
    assert seen == [(bytes, bytes)]


def test_without_a_configured_secret_nothing_is_applied(env, monkeypatch):
    monkeypatch.delenv(webhook.SECRET_ENV)
    r = env.post(event(), signed(event()))
    assert r.status_code == 500 and env.store.get("TEST-ID-0001").status == SENT


def test_a_signed_body_that_is_not_an_event_is_422(env):
    body = json.dumps({"event_id": "EVT-1", "extra": 1}).encode()
    assert env.post(body, signed(body)).status_code == 422


def test_an_event_naming_another_contract_than_its_envelope_is_422(env):
    body = event(contract_id="TEST-ID-0002")
    assert env.post(body, signed(body)).status_code == 422
    assert env.store.get("TEST-ID-0001").status == SENT


def test_a_second_outcome_for_a_signed_envelope_is_409(env):
    env.post(event(), signed(event()))
    body = event(event_id="EVT-0002", kind="envelope.declined")
    assert env.post(body, signed(body)).status_code == 409
    assert env.store.get("TEST-ID-0001").status == SIGNED


def test_the_signing_secret_never_reaches_a_log_line_an_error_text_or_the_db(
    env, caplog, monkeypatch
):
    secret = fake_secret()
    caplog.set_level(logging.DEBUG)
    texts = []
    for body, headers in (
        (event(), signed(event(), secret="wrong-value")),
        (event(), {**signed(event()), webhook.TIMESTAMP_HEADER: "1"}),
        (b"{not json", signed(b"{not json")),
        (event(), signed(event())),
        (event(), signed(event())),
    ):
        texts.append(env.post(body, headers).text)
    monkeypatch.delenv(webhook.SECRET_ENV)
    texts.append(env.post(event(), signed(event())).text)
    with pytest.raises(webhook.SecretMissing) as err:
        webhook.load_secret()
    texts.append(str(err.value))
    asyncio.run(asyncio.sleep(0))
    everything = "\n".join(texts + [r.getMessage() for r in caplog.records] + [env.store.dump()])
    assert secret not in everything and secret.encode().hex() not in everything
    assert "webhook rejected" in everything


def _unchanged(env, before):
    return env.store.dump() == before and env.notified == []


@pytest.mark.parametrize("ts", ["9" * 400, "9" * 5000])
def test_a_digits_only_timestamp_that_is_too_long_is_401_not_500(env, ts):
    before = env.store.dump()
    body = event()
    headers = {**signed(body), webhook.TIMESTAMP_HEADER: ts}
    assert env.post(body, headers).status_code == 401
    assert _unchanged(env, before)


def test_a_non_ascii_digit_timestamp_as_the_server_decodes_it_is_refused(env):
    from starlette.datastructures import Headers

    body = event()
    good = signed(body)[webhook.SIGNATURE_HEADER].encode()
    # starlette decodes header bytes as latin-1: byte 0xB2 arrives as the str "²" (isdigit true)
    raw = Headers(raw=[(b"x-esign-timestamp", "²".encode("latin-1")), (b"x-esign-signature", good)])
    assert raw.get(webhook.TIMESTAMP_HEADER) == "²"
    reason = webhook.verify(fake_secret().encode(), raw, body, NOW)
    assert reason == "missing or malformed signature headers"


def test_the_signature_covers_the_timestamp_exactly_as_sent(env):
    before = env.store.dump()
    body = event()
    # 12 characters: inside the length bound, so only the MAC itself can refuse it
    headers = {**signed(body), webhook.TIMESTAMP_HEADER: "00" + str(int(NOW))}
    assert env.post(body, headers).status_code == 401
    assert _unchanged(env, before)


def test_an_unsigned_malformed_body_is_401_before_the_body_is_read(env):
    before = env.store.dump()
    headers = {**signed(event()), webhook.SIGNATURE_HEADER: "v1=" + "0" * 64}
    assert env.post(b"{not json", headers).status_code == 401
    assert _unchanged(env, before)


def test_a_known_event_id_with_another_kind_is_409_and_the_same_event_stays_duplicate(env):
    assert env.post(event(), signed(event())).status_code == 200
    before = env.store.dump()
    other = event(kind="envelope.declined")
    r = env.post(other, signed(other))
    assert r.status_code == 409 and env.store.dump() == before
    again = env.post(event(), signed(event()))
    assert again.status_code == 200 and again.json() == {"result": "duplicate"}
    assert env.store.dump() == before and len(env.notified) == 1


def test_a_known_event_id_for_another_envelope_is_409_and_changes_nothing(env):
    env.store.create("TEST-ID-0002", 4102, {"contract_id": "TEST-ID-0002"})
    env.store.mark_sent("TEST-ID-0002", "ENV-0002")
    assert env.post(event(), signed(event())).status_code == 200
    before = env.store.dump()
    other = event(envelope_id="ENV-0002", contract_id="TEST-ID-0002")
    assert env.post(other, signed(other)).status_code == 409
    assert env.store.dump() == before and env.store.get("TEST-ID-0002").status == SENT
