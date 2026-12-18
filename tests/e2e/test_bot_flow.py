from __future__ import annotations

import json

from conftest import run

from docs_agent import roundtrip
from docs_agent.bot import handlers
from docs_agent.providers import ProviderError
from docs_agent.schema import FIELDS
from docs_agent.simulate import BASE, BASE_TEXT, answer
from docs_agent.store import SENT, SIGNED

CHAT = 4101


def nulls(**values):
    return json.dumps({**dict.fromkeys(FIELDS), **values})


def test_start_greets_and_a_complete_request_is_signed_end_to_end(make_harness):
    h = make_harness([(BASE_TEXT, [answer()])])
    run(h.send(CHAT, "/start"))
    assert "equipment rental request" in h.session.texts(CHAT)[0]
    run(h.send(CHAT, BASE_TEXT))
    contract = h.store.get("TEST-ID-0901")
    assert contract.status == SENT
    docs = h.session.sent("sendDocument", CHAT)
    assert [d["document"]["filename"] for d in docs] == ["TEST-ID-0901.docx", "TEST-ID-0901.pdf"]
    assert "sent for e-signature to ada.wrenley@example.com" in h.session.texts(CHAT)[-1]
    run(h.sign(contract.envelope_id))
    assert h.store.get("TEST-ID-0901").status == SIGNED
    assert h.session.texts(CHAT)[-1] == "Agreement TEST-ID-0901 was signed by the lessee."


def test_missing_fields_are_asked_for_and_the_answer_completes_the_record(make_harness):
    first = "Draft TEST-ID-0901 for Varnholt Stagecraft, scissor lifts, total 4,800.00 EUR."
    reply = "Deposit 900.00 EUR, the rest as in my first message."
    partial = {k: v for k, v in BASE.items() if k != "deposit_eur"}
    h = make_harness([(first, [nulls(**partial)]), (reply, [nulls(deposit_eur="900.00")])])
    run(h.send(CHAT, first))
    asked = h.session.texts(CHAT)[-1]
    assert "Missing: deposit in EUR." in asked and "(question 1 of 2)" in asked
    assert h.store.get("TEST-ID-0901") is None
    run(h.send(CHAT, reply))
    assert h.store.get("TEST-ID-0901").fields["deposit_eur"] == "900.00"


def test_after_two_questions_the_chat_stops_with_one_clear_message(make_harness):
    h = make_harness(
        [("a", [nulls(contract_id="TEST-ID-0901")]), ("b", [nulls()]), ("c", [nulls()])]
    )
    for text in ("a", "b", "c"):
        run(h.send(CHAT, text))
    texts = h.session.texts(CHAT)
    assert len(texts) == 3 and "(question 2 of 2)" in texts[1]
    assert texts[2].startswith("I still cannot draft the agreement: missing lessor company")
    assert "Nothing was drafted or sent" in texts[2]
    run(h.send(CHAT, "d"))  # a new request starts from zero again
    assert "(question 1 of 2)" in h.session.texts(CHAT)[-1]


def test_an_unreadable_answer_after_the_repair_asks_the_user(make_harness):
    h = make_harness([(BASE_TEXT, ["{broken", "still broken"])])
    run(h.send(CHAT, BASE_TEXT))
    assert "could not read the request reliably" in h.session.texts(CHAT)[-1]
    assert [k for k, _, _ in h.provider.calls] == ["extract", "repair"]


def test_cancel_drops_the_draft(make_harness):
    h = make_harness([("a", [nulls(contract_id="TEST-ID-0901")]), ("b", [nulls(quantity=2)])])
    run(h.send(CHAT, "a"))
    run(h.send(CHAT, "/cancel"))
    run(h.send(CHAT, "b"))
    assert "contract reference" in h.session.texts(CHAT)[-1]


def test_status_shows_only_agreements_of_the_same_chat(make_harness):
    h = make_harness([(BASE_TEXT, [answer()])])
    run(h.send(CHAT, BASE_TEXT))
    run(h.send(CHAT, "/status TEST-ID-0901"))
    assert h.session.texts(CHAT)[-1] == "Agreement TEST-ID-0901: sent for signature."
    run(h.send(4999, "/status TEST-ID-0901"))
    assert "I know no agreement" in h.session.texts(4999)[-1]


def test_a_provider_failure_is_one_message_and_nothing_is_drafted(make_harness):
    h = make_harness()

    def down(system, user):
        raise ProviderError("no valid reply")

    h.provider.respond = down
    run(h.send(CHAT, BASE_TEXT))
    assert "extraction service is not available" in h.session.texts(CHAT)[-1]
    assert h.store.get("TEST-ID-0901") is None


def test_a_reference_that_exists_is_refused(make_harness):
    h = make_harness([(BASE_TEXT, [answer()])])
    run(h.send(CHAT, BASE_TEXT))
    run(h.send(CHAT, BASE_TEXT))
    assert h.session.texts(CHAT)[-1] == "Agreement TEST-ID-0901 already exists; nothing was sent."
    assert len(h.deliveries()) == 0 and len(h.esign_app.state.mock.envelopes) == 1


def test_a_failed_round_trip_blocks_signing(make_harness, monkeypatch):
    h = make_harness([(BASE_TEXT, [answer()])])
    real = roundtrip.check

    def lossy(record, docx_path, pdf_path):
        rt = real(record, docx_path, pdf_path)
        return roundtrip.RoundTrip(rt.docx_missing, ["deposit_eur"])

    monkeypatch.setattr(handlers.roundtrip, "check", lossy)
    run(h.send(CHAT, BASE_TEXT))
    assert "failed the output check (deposit in EUR not found" in h.session.texts(CHAT)[-1]
    assert h.esign_app.state.mock.envelopes == {}
    assert h.session.sent("sendDocument", CHAT) == []
    assert h.store.get("TEST-ID-0901").status == "drafted"


def test_a_signing_service_failure_leaves_the_draft_unsent(make_harness):
    h = make_harness([(BASE_TEXT, [answer(contact_email="ada.wrenley@example.com")])])
    h.esign.http.base_url = "http://esign.test/missing"
    run(h.send(CHAT, BASE_TEXT))
    assert "signing service failed (signing service answered HTTP 404)" in h.session.texts(CHAT)[-1]
    assert h.store.get("TEST-ID-0901").status == "drafted"


def test_two_sums_with_the_second_written_with_the_euro_sign_after_it_are_asked(make_harness):
    text = BASE_TEXT.replace("Total rent 4,800.00 EUR", "Total rent 4,800.00 EUR, or maybe 5200 €")
    h = make_harness([(text, [answer()])])
    run(h.send(CHAT, text))
    asked = h.session.texts(CHAT)[-1]
    assert "two different sums" in asked and "4,800.00 EUR and 5,200.00 EUR" in asked
    assert h.store.get("TEST-ID-0901") is None and h.esign_app.state.mock.envelopes == {}


def test_one_sum_written_with_the_euro_sign_after_it_is_drafted_and_sent_once(make_harness):
    for spelling in ("Total rent 4800 €, deposit 900 €", "Total rent 4800€, deposit 900€"):
        text = BASE_TEXT.replace("Total rent 4,800.00 EUR, deposit 900.00 EUR", spelling)
        h = make_harness([(text, [answer()])])
        for _ in range(3):
            run(h.send(CHAT, text))
        assert h.store.get("TEST-ID-0901").status == SENT, spelling
        assert len(h.esign_app.state.mock.envelopes) == 1, spelling


def test_a_reference_left_drafted_by_a_failed_check_is_drafted_again_by_the_same_chat(
    make_harness, monkeypatch
):
    h = make_harness([(BASE_TEXT, [answer(), answer()])])
    real = roundtrip.check
    monkeypatch.setattr(
        handlers.roundtrip, "check", lambda r, d, p: roundtrip.RoundTrip([], ["lessor_name"])
    )
    run(h.send(CHAT, BASE_TEXT))
    assert "failed the output check" in h.session.texts(CHAT)[-1]
    assert h.store.get("TEST-ID-0901").status == "drafted"
    monkeypatch.setattr(handlers.roundtrip, "check", real)
    run(h.send(CHAT, BASE_TEXT))
    assert h.store.get("TEST-ID-0901").status == SENT
    assert len(h.esign_app.state.mock.envelopes) == 1
    assert "sent for e-signature" in h.session.texts(CHAT)[-1]
    moves = [(t["from_status"], t["to_status"]) for t in h.store.transitions("TEST-ID-0901")]
    assert moves == [(None, "drafted"), ("drafted", "drafted"), ("drafted", SENT)]


def test_a_reference_left_drafted_by_a_signing_failure_is_sent_on_the_next_request(make_harness):
    h = make_harness([(BASE_TEXT, [answer(), answer()])])
    good = h.esign.http.base_url
    h.esign.http.base_url = "http://esign.test/missing"
    run(h.send(CHAT, BASE_TEXT))
    assert h.store.get("TEST-ID-0901").status == "drafted"
    h.esign.http.base_url = good
    run(h.send(CHAT, BASE_TEXT))
    assert h.store.get("TEST-ID-0901").status == SENT
    assert len(h.esign_app.state.mock.envelopes) == 1


def test_another_chats_reference_gets_the_same_answer_as_status(make_harness, monkeypatch):
    h = make_harness([(BASE_TEXT, [answer(), answer()])])
    monkeypatch.setattr(
        handlers.roundtrip, "check", lambda r, d, p: roundtrip.RoundTrip([], ["lessor_name"])
    )
    run(h.send(CHAT, BASE_TEXT))
    run(h.send(4999, BASE_TEXT))
    run(h.send(4999, "/status TEST-ID-0901"))
    texts = h.session.texts(4999)
    assert texts[0] == texts[1] == handlers.UNKNOWN_REFERENCE
    assert h.store.get("TEST-ID-0901").chat_id == CHAT
    assert h.store.get("TEST-ID-0901").status == "drafted"


def test_a_private_chat_update_has_one_id_for_the_chat_and_the_user(make_harness, monkeypatch):
    from docs_agent import simulate

    seen = []
    real = simulate.text_update
    monkeypatch.setattr(
        simulate, "text_update", lambda *a, **kw: seen.append(real(*a, **kw)) or seen[-1]
    )
    h = make_harness()
    run(h.send(CHAT, "/start"))
    msg = seen[0]["message"]
    assert msg["chat"]["type"] == "private" and msg["chat"]["id"] == msg["from"]["id"] == CHAT
