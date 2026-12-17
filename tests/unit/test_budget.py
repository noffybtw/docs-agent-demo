from __future__ import annotations

import fcntl
import json
import threading

import pytest

from docs_agent.providers import HARD_CAP, BudgetExceeded, CallBudget


def test_the_cap_refuses_call_n_plus_one_and_counts_every_kind(tmp_path):
    b = CallBudget(tmp_path / "calls.jsonl", 3, now=lambda: "t")
    assert [b.spend(k, "m", "R") for k in ("extract", "repair", "retry")] == [1, 2, 3]
    with pytest.raises(BudgetExceeded):
        b.spend("extract", "m")
    rows = [json.loads(x) for x in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert [r["kind"] for r in rows] == ["extract", "repair", "retry"] and b.used() == 3


def test_the_cap_has_a_hard_upper_bound_of_forty():
    assert HARD_CAP == 40
    with pytest.raises(ValueError):
        CallBudget("x", HARD_CAP + 1)


def test_spend_waits_for_the_lock_on_the_counter_file(tmp_path):
    path = tmp_path / "calls.jsonl"
    b = CallBudget(path, 2, now=lambda: "t")
    done = threading.Event()
    with path.open("a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        t = threading.Thread(target=lambda: (b.spend("extract", "m"), done.set()))
        t.start()
        assert not done.wait(1.0)
        fcntl.flock(fh, fcntl.LOCK_UN)
    t.join(5)
    assert done.is_set() and b.used() == 1
