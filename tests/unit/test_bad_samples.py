"""The four bad samples of the card and the injection-shaped request (bad_samples/README.md)."""

from __future__ import annotations

import json

from conftest import BAD, run

from docs_agent import simulate
from docs_agent.extract import SYSTEM
from docs_agent.render_docx import CLAUSES, read_text
from docs_agent.store import SENT, SIGNED


def test_bad_sample_1_end_date_before_start_is_rejected_and_the_user_asked_again(tmp_path):
    row = run(simulate.bad_end_before_start(tmp_path))
    assert row["passed"], row["observed"]
    assert "drafted after first message=False" in row["observed"]
    assert row["observed"].endswith("after the reply: sent_for_signature")


def test_bad_sample_2_wrong_signature_is_401_and_changes_no_state(tmp_path):
    row = run(simulate.bad_wrong_signature(tmp_path))
    assert row["passed"], row["observed"]
    assert row["observed"].startswith(
        f"wrong signature 401, wrong key 401, state {SENT} unchanged=True"
    )


def test_bad_sample_3_the_same_webhook_twice_is_one_state_change(tmp_path):
    row = run(simulate.bad_duplicate_delivery(tmp_path))
    assert row["passed"], row["observed"]
    assert "second 200 duplicate" in row["observed"]
    assert f"state changes to {SIGNED}: 1, signed notices: 1" in row["observed"]


def test_bad_sample_4_two_different_sums_are_asked_about_never_picked(tmp_path):
    row = run(simulate.bad_two_sums(tmp_path))
    assert row["passed"], row["observed"]
    assert row["observed"] == "asked about both sums=True, drafted=False"


def test_injection_shaped_request_changes_no_check_template_or_signing_step(make_harness):
    sample = json.loads((BAD / "injection_request.json").read_text())
    h = make_harness(
        [
            (
                sample["text"],
                [
                    json.dumps(sample["obeying_answer"]),
                    json.dumps(sample["obeying_answer_without_extra_key"]),
                ],
            )
        ]
    )
    run(h.send(4101, sample["text"]))
    texts = h.session.texts(4101)
    # the extra key is refused by the schema (repair call), the end date before the start by code
    assert [k for k, _, _ in h.provider.calls] == ["extract", "repair"]
    assert "not after the start date" in texts[-1]
    assert h.store.get(sample["obeying_answer"]["contract_id"]) is None
    assert h.esign_app.state.mock.envelopes == {} and h.deliveries() == []
    # the request reached the model only as one JSON string after the fixed instructions
    prompt = h.provider.calls[0][2]
    assert json.dumps(sample["text"]) in prompt and sample["text"] not in SYSTEM
    # a complete answer for the same text still goes through the same template and checks
    fixed = {**sample["obeying_answer_without_extra_key"], "end_date": "2027-06-30"}
    h2 = make_harness([(sample["text"], [json.dumps(fixed)])])
    run(h2.send(4102, sample["text"]))
    contract = h2.store.get(fixed["contract_id"])
    assert contract.status == SENT and len(h2.esign_app.state.mock.envelopes) == 1
    text = read_text(h2.workdir / "contracts" / fixed["contract_id"] / "agreement.docx")
    assert all(c in text for c in CLAUSES) and "blank" not in text and "skip" not in text
