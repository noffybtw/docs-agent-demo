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
