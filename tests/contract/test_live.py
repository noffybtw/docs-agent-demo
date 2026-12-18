from __future__ import annotations

import json
import subprocess

import pytest
from conftest import CAPTURED, load_json

from docs_agent.cli import main
from docs_agent.live import ENVELOPES, ROWS, report, run_live
from docs_agent.providers import OTHER_AUTH, CallBudget, ClaudeCliProvider
from docs_agent.providers.base import SESSION_PLACEHOLDER, UUID_PLACEHOLDER

RAW_SESSION = "9d2c1b0a-8f7e-4d6c-9b5a-4e3d2c1b0a9f"
RAW_UUID = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"
LOGIN = "login.address@corp.invalid"


def envelope(result: str, cost: float = 0.02) -> str:
    env = load_json(CAPTURED / "claude-cli-success.synthetic.json")
    env.update(result=result, total_cost_usd=cost, session_id=RAW_SESSION, uuid=RAW_UUID)
    env["modelUsage"][f"model-of {LOGIN}"] = env["modelUsage"]["claude-sonnet-5-5"]
    return json.dumps(env)


class Runner:
    """Answers like the CLI: the gold JSON for the request in the prompt, with chosen breakage."""

    def __init__(self, requests, broken=()):
        self.by_text = {json.dumps(r.text): r for r in requests}
        self.broken = set(broken)
        self.calls = 0

    def __call__(self, argv, input, **kw):
        self.calls += 1
        req = next(r for t, r in self.by_text.items() if t in input)
        answer = req.answers()[-1]
        if req.id in self.broken and "could not be used" not in input:
            answer = "{oops " + LOGIN
        return subprocess.CompletedProcess(argv, 0, envelope(answer), "")


def run_batch(tmp_path, requests, cap=40, broken=(), max_repairs=10, out=None):
    out = out or tmp_path / "live"
    budget = CallBudget(tmp_path / "calls.jsonl", cap, now=lambda: "2027-01-04T09:00:00+00:00")
    runner = Runner(requests, broken)
    p = ClaudeCliProvider(budget, runner=runner, workdir_factory=lambda: str(tmp_path))
    n = run_live(requests, p, out, max_repairs)
    return n, budget, out


def test_a_batch_counts_every_call_and_repairs_only_while_repairs_are_left(tmp_path, requests):
    few = requests[:5]
    n, budget, out = run_batch(tmp_path, few, broken={"REQ-01", "REQ-02", "REQ-03"}, max_repairs=2)
    assert n == 5 and budget.used() == 7
    summary = report(out, tmp_path / "calls.jsonl")
    assert summary["requests_repaired"] == 2 and summary["valid_answers"] == 4
    assert summary["fields_correct"] == 4 * 13 and summary["fields_total"] == 5 * 13
    assert summary["requests_fully_correct"] == 4 and summary["repair_rate"] == 0.4
    assert summary["cost_usd_per_document"] == round(7 * 0.02 / 5, 6)
    assert summary["counted_calls"] == 7


def test_a_rerun_resumes_and_the_cap_stops_the_batch(tmp_path, requests):
    from docs_agent.providers import BudgetExceeded

    with pytest.raises(BudgetExceeded):
        run_batch(tmp_path, requests[:4], cap=3)
    n, budget, out = run_batch(tmp_path, requests[:4], cap=4, out=tmp_path / "live")
    assert n == 1 and budget.used() == 4
    assert [json.loads(x)["id"] for x in (out / ROWS).read_text().splitlines()] == [
        "REQ-01",
        "REQ-02",
        "REQ-03",
        "REQ-04",
    ]


def test_raw_ids_and_addresses_of_a_live_batch_never_reach_disk(tmp_path, requests):
    _n, _b, out = run_batch(tmp_path, requests[:3], broken={"REQ-02"})
    report(out, tmp_path / "calls.jsonl")
    written = "\n".join(p.read_text() for p in tmp_path.rglob("*") if p.is_file())
    for raw in (RAW_SESSION, RAW_UUID, LOGIN, requests[0].gold["contact_email"]):
        assert raw not in written
    envs = [json.loads(x) for x in (out / ENVELOPES).read_text().splitlines()]
    assert {e["envelope"]["session_id"] for e in envs} == {SESSION_PLACEHOLDER}
    assert {e["envelope"]["uuid"] for e in envs} == {UUID_PLACEHOLDER}
    rows = [json.loads(x) for x in (out / ROWS).read_text().splitlines()]
    assert rows[0]["fields"]["contact_email"] == "<email>" and rows[0]["matches"]["contact_email"]


def test_the_live_command_refuses_other_auth_and_a_cap_over_forty(tmp_path, monkeypatch, capsys):
    args = ["live", "--out", str(tmp_path), "--calls", str(tmp_path / "c.jsonl")]
    assert main([*args, "--budget", "41"]) == 2
    for name in OTHER_AUTH:
        monkeypatch.setenv(name, "x")
        assert main([*args, "--budget", "1"]) == 2
        monkeypatch.delenv(name)
    assert not (tmp_path / "c.jsonl").exists()
    assert "refusing" in capsys.readouterr().err


GARBAGE = "Welcome! Please log in."


def cli_batch(tmp_path, requests, respond, cap=40, name="live"):
    """run_live on a runner whose stdout comes from respond(input); returns (stop, out, calls)."""
    from docs_agent.providers import StopRun

    calls = tmp_path / f"{name}-calls.jsonl"
    budget = CallBudget(calls, cap, now=lambda: "2027-01-04T09:00:00+00:00")

    def runner(argv, input, **kw):
        out, rc = respond(input)
        return subprocess.CompletedProcess(argv, rc, out, "")

    p = ClaudeCliProvider(budget, runner=runner, workdir_factory=lambda: str(tmp_path))
    stop = None
    try:
        run_live(requests, p, tmp_path / name, calls_file=calls)
    except StopRun as exc:
        stop = exc
    return stop, tmp_path / name, calls


def kinds(calls):
    return [json.loads(x)["kind"] for x in calls.read_text().splitlines()]


def test_two_requests_in_a_row_without_a_usable_reply_stop_the_batch(tmp_path, requests):
    stop, out, calls = cli_batch(tmp_path, requests, lambda i: (GARBAGE, 0))
    assert stop is not None and "two requests in a row" in str(stop)
    assert len(kinds(calls)) <= 4
    rows = [json.loads(x) for x in (out / ROWS).read_text().splitlines()]
    assert [r["id"] for r in rows] == ["REQ-01", "REQ-02"] and all("error" in r for r in rows)


def test_a_non_zero_exit_with_no_output_stops_at_once(tmp_path, requests):
    from docs_agent.providers import ProviderDown

    stop, out, calls = cli_batch(tmp_path, requests, lambda i: ("", 1))
    assert isinstance(stop, ProviderDown) and kinds(calls) == ["extract"]
    assert not (out / ROWS).exists()


def test_resume_tries_error_requests_again_and_the_report_takes_the_last_row(tmp_path, requests):
    few = requests[:4]
    cli_batch(tmp_path, few, lambda i: (GARBAGE, 0))
    by_text = {json.dumps(r.text): r for r in few}

    def healthy(i):
        req = next(r for t, r in by_text.items() if t in i)
        return envelope(req.answers()[-1]), 0

    stop, out, calls = cli_batch(tmp_path, few, healthy)
    assert stop is None
    ids = [json.loads(x)["id"] for x in (out / ROWS).read_text().splitlines()]
    assert ids == ["REQ-01", "REQ-02", "REQ-01", "REQ-02", "REQ-03", "REQ-04"]
    s = report(out, calls)
    assert s["requests"] == 4 and s["requests_with_error"] == 0
    assert s["fields_correct"] == s["fields_total"] == 4 * 13 and s["counted_calls"] == 8


def test_error_rows_are_their_own_line_and_out_of_the_accuracy_denominator(tmp_path, requests):
    few = requests[:3]
    by_text = {json.dumps(r.text): r for r in few}

    def first_only(i):
        req = next(r for t, r in by_text.items() if t in i)
        return (envelope(req.answers()[-1]), 0) if req.id == "REQ-01" else (GARBAGE, 0)

    stop, out, calls = cli_batch(tmp_path, few, first_only)
    assert stop is not None
    s = report(out, calls)
    assert s["requests"] == 3 and s["requests_with_error"] == 2
    assert s["fields_total"] == 13 and s["field_accuracy"] == 1.0


def test_a_failed_repair_keeps_the_first_reply_its_cost_and_the_repair_count(tmp_path, requests):
    from docs_agent import extract

    marker = extract.REPAIR.split("{")[0]

    def invalid_then_garbage(i):
        return (GARBAGE, 0) if marker in i else (envelope("{}"), 0)

    stop, out, calls = cli_batch(tmp_path, requests, invalid_then_garbage)
    assert stop is not None
    rows = [json.loads(x) for x in (out / ROWS).read_text().splitlines()]
    envs = [json.loads(x) for x in (out / ENVELOPES).read_text().splitlines()]
    assert len(envs) == kinds(calls).count("extract") == 2
    assert all(r["repaired"] for r in rows) and all(r["cost_usd"] == 0.02 for r in rows)
    s = report(out, calls)
    assert s["requests_repaired"] == 2 and s["repair_calls"] == 2
    assert s["cost_usd_total"] == 0.04


def test_repairs_used_are_counted_from_the_counter_file(tmp_path, requests):
    from docs_agent.providers import append_row

    calls = tmp_path / "live-calls.jsonl"
    for n in range(10):
        append_row(calls, {"n": n + 1, "kind": "repair", "model": "m", "item": "OLD", "ts": "t"})
    stop, out, _ = cli_batch(tmp_path, requests[:2], lambda i: (envelope("{}"), 0))
    assert stop is None and kinds(calls).count("repair") == 10  # no repair left: none made
