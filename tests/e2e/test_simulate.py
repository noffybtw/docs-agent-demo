from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from conftest import REQUESTS, ROOT

from docs_agent import simulate
from docs_agent.cli import main

RAW = ROOT / "results" / "20261218-fix-offline"


def test_simulate_drives_all_thirty_requests_to_signed_offline(tmp_path):
    summary = simulate.simulate(REQUESTS, tmp_path / "out", workdir=tmp_path / "work")
    assert summary["requests"] == summary["signed"] == 30
    assert summary["fields_correct"] == summary["fields_total"] == 390
    assert summary["requests_repaired"] == 2 and summary["extraction_calls"] == 32
    rows = [json.loads(x) for x in (tmp_path / "out" / "simulate.jsonl").read_text().splitlines()]
    repaired = {r["id"] for r in rows if r["repaired"]}
    assert repaired == {"REQ-07", "REQ-19"}
    assert all(r["documents_sent"] == 2 and r["bot_messages"] == 4 for r in rows)


def test_simulate_and_bad_sample_outputs_equal_the_committed_raw_files(tmp_path):
    if not RAW.is_dir():
        pytest.skip("raw files come with the results commit")
    simulate.simulate(REQUESTS, tmp_path / "sim", workdir=tmp_path / "w1")
    simulate.bad_samples(tmp_path / "bad", workdir=tmp_path / "w2")
    for name in ("simulate.jsonl", "summary.json", "summary.md"):
        assert (tmp_path / "sim" / name).read_bytes() == (RAW / "simulate" / name).read_bytes()
    for name in ("bad-samples.md", "bad-samples.jsonl"):
        assert (tmp_path / "bad" / name).read_bytes() == (RAW / "bad-samples" / name).read_bytes()


def test_outputs_are_the_same_bytes_from_interpreters_with_other_hash_seeds(tmp_path):
    outs = []
    for seed in ("1", "2"):
        out = tmp_path / f"seed{seed}"
        env = {**os.environ, "PYTHONHASHSEED": seed}
        subprocess.run(
            [
                sys.executable,
                "-m",
                "docs_agent",
                "simulate",
                "--requests",
                str(REQUESTS),
                "--out",
                str(out),
            ],
            check=True,
            env=env,
            capture_output=True,
            cwd=ROOT,
        )
        outs.append((out / "simulate.jsonl").read_bytes())
    assert outs[0] == outs[1]


def test_demo_command_exits_zero_and_says_where_the_output_went(tmp_path, capsys):
    assert main(["demo", "--out", str(tmp_path)]) == 0
    printed = capsys.readouterr().out
    assert "requests 30, signed 30, fields correct 390/390" in printed
    assert f"simulate output written to {tmp_path / 'simulate'}" in printed
    assert printed.count("PASS ") == 4 and "FAIL" not in printed


def test_bad_input_files_end_in_one_error_line_and_exit_two(tmp_path, capsys):
    missing = tmp_path / "nope.yaml"
    assert main(["simulate", "--requests", str(missing), "--out", str(tmp_path)]) == 2
    broken = tmp_path / "broken.yaml"
    broken.write_text("- id: X\n  text: short\n")
    assert main(["simulate", "--requests", str(broken), "--out", str(tmp_path)]) == 2
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 2 and all(line.startswith("cannot read") for line in err)


def test_sample_page_command_writes_the_committed_svg(tmp_path):
    out = tmp_path / "page.svg"
    assert main(["sample-page", "--out", str(out)]) == 0
    assert out.read_text() == (ROOT / "docs" / "sample-page.svg").read_text()
