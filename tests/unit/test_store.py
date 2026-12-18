from __future__ import annotations

import pytest

from docs_agent.store import DECLINED, SENT, SIGNED, ContractExists, Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "s.db", now=lambda: "2027-01-04T09:00:00+00:00")
    s.create("TEST-ID-0001", 4101, {"contract_id": "TEST-ID-0001"})
    s.mark_sent("TEST-ID-0001", "ENV-0001")
    return s


def test_a_contract_reference_can_be_created_once(store):
    with pytest.raises(ContractExists):
        store.create("TEST-ID-0001", 4102, {})
    assert store.get("TEST-ID-0001").chat_id == 4101


def test_an_event_is_applied_once_by_its_id(store):
    assert store.apply_event("EVT-1", "ENV-0001", "envelope.signed").result == "applied"
    assert store.apply_event("EVT-1", "ENV-0001", "envelope.signed").result == "duplicate"
    assert store.get("TEST-ID-0001").status == SIGNED
    assert [t["to_status"] for t in store.transitions()] == ["drafted", SENT, SIGNED]
    assert len(store.events()) == 1


def test_a_second_outcome_after_signing_is_not_allowed_and_changes_nothing(store):
    store.apply_event("EVT-1", "ENV-0001", "envelope.signed")
    assert store.apply_event("EVT-2", "ENV-0001", "envelope.declined").result == "not_allowed"
    assert store.get("TEST-ID-0001").status == SIGNED and len(store.events()) == 1


def test_unknown_envelope_or_kind_changes_nothing(store):
    before = store.dump()
    assert store.apply_event("EVT-9", "ENV-9999", "envelope.signed").result == "unknown_envelope"
    assert store.apply_event("EVT-9", "ENV-0001", "envelope.exploded").result == "unknown_kind"
    assert store.dump() == before


def test_declined_is_a_final_state_too(tmp_path):
    s = Store(tmp_path / "d.db", now=lambda: "t")
    s.create("TEST-ID-0002", 1, {})
    with pytest.raises(ValueError):
        s.mark_sent("TEST-ID-0404", "ENV-1")
    s.mark_sent("TEST-ID-0002", "ENV-1")
    assert s.apply_event("E1", "ENV-1", "envelope.declined").result == "applied"
    assert s.get("TEST-ID-0002").status == DECLINED


def test_a_known_event_id_with_another_envelope_or_kind_is_a_conflict(store):
    store.create("TEST-ID-0002", 4101, {})
    store.mark_sent("TEST-ID-0002", "ENV-0002")
    assert store.apply_event("EVT-1", "ENV-0001", "envelope.signed").result == "applied"
    before = store.dump()
    assert store.apply_event("EVT-1", "ENV-0001", "envelope.declined").result == "event_id_conflict"
    assert store.apply_event("EVT-1", "ENV-0002", "envelope.signed").result == "event_id_conflict"
    assert store.apply_event("EVT-1", "ENV-0001", "envelope.signed").result == "duplicate"
    assert store.dump() == before


def test_only_a_drafted_reference_of_the_same_chat_can_be_drafted_again(tmp_path):
    s = Store(tmp_path / "r.db", now=lambda: "t")
    s.create("TEST-ID-0003", 7, {"v": 1})
    assert s.redraft("TEST-ID-0003", 7, {"v": 2}).fields == {"v": 2}
    with pytest.raises(ContractExists):
        s.redraft("TEST-ID-0003", 8, {"v": 3})
    s.mark_sent("TEST-ID-0003", "ENV-3")
    with pytest.raises(ContractExists):
        s.redraft("TEST-ID-0003", 7, {"v": 4})
    with pytest.raises(ContractExists):
        s.redraft("TEST-ID-0404", 7, {})
    moves = [(t["from_status"], t["to_status"]) for t in s.transitions("TEST-ID-0003")]
    assert moves == [(None, "drafted"), ("drafted", "drafted"), ("drafted", SENT)]
    assert s.get("TEST-ID-0003").fields == {"v": 2}
