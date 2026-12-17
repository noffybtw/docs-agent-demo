from __future__ import annotations

import json

from docs_agent import render_docx
from docs_agent.cli import main
from docs_agent.live import ROWS


def test_make_template_writes_a_docx_with_every_placeholder(tmp_path, capsys):
    out = tmp_path / "t.docx"
    assert main(["make-template", "--out", str(out)]) == 0
    assert len(render_docx.placeholders(out)) == 13
    assert "template written to" in capsys.readouterr().out


def test_live_report_reads_only_the_stored_rows(tmp_path, capsys):
    row = {
        "id": "REQ-01",
        "valid": True,
        "repaired": True,
        "cost_usd": 0.05,
        "matches": {f"f{i}": i < 12 for i in range(13)},
    }
    (tmp_path / ROWS).write_text(json.dumps(row) + "\n")
    (tmp_path / "calls.jsonl").write_text('{"n": 1}\n{"n": 2}\n')
    assert (
        main(["live-report", "--out", str(tmp_path), "--calls", str(tmp_path / "calls.jsonl")]) == 0
    )
    printed = capsys.readouterr().out
    assert "fields_correct: 12" in printed and "repair_rate: 1.0" in printed
    assert "counted_calls: 2" in printed and "cost_usd_per_document: 0.05" in printed
    assert json.loads((tmp_path / "live-summary.json").read_text())["requests_fully_correct"] == 0
