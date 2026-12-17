"""Part 2 (live): field-level extraction accuracy on the synthetic requests through the CLI.

One extraction call per request, a schema-repair call for an invalid answer while repairs are
left (default ten), every call counted against the cap in the counter file. Resumable: a request
that already has a row is skipped. The comparison with the gold record happens in memory, before
anything is written; the stored row holds the per-field verdicts and the extracted values with
every e-mail masked (the scrub of append_row), so the report is computed from stored rows only.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .evalset import EvalRequest, field_matches
from .extract import extract
from .providers import Provider, ProviderError, StopRun, append_row, read_rows
from .providers.budget import utc_now
from .schema import FIELDS, to_json_fields

PROJECT = "docs-agent-demo"
MAX_REPAIRS = 10
ROWS, ENVELOPES, SUMMARY_JSON, SUMMARY_MD = (
    "extractions.jsonl",
    "envelopes.jsonl",
    "live-summary.json",
    "live-summary.md",
)


def run_live(
    requests: list[EvalRequest], provider: Provider, out: Path, max_repairs: int = MAX_REPAIRS
) -> int:
    out = Path(out)
    rows = read_rows(out / ROWS)
    done = {r["id"] for r in rows}
    repairs = sum(r["repaired"] for r in rows)
    n = 0
    for req in requests:
        if req.id in done:
            continue
        try:
            got = extract(provider, req.text, req.id, allow_repair=repairs < max_repairs)
        except StopRun:
            raise
        except ProviderError as exc:
            append_row(
                out / ROWS,
                {
                    "id": req.id,
                    "ts": utc_now(),
                    "project": PROJECT,
                    "requested_model": provider.model,
                    "error": str(exc),
                    "valid": False,
                    "repaired": False,
                    "fields": {},
                    "matches": dict.fromkeys(FIELDS, False),
                    "cost_usd": None,
                    "duration_ms": None,
                    "calls": None,
                },
            )
            n += 1
            continue
        repairs += got.repaired
        fields = to_json_fields(got.draft.known()) if got.draft is not None else {}
        matches = field_matches(fields, req.gold_record())
        costs = [c.cost_usd for c in got.completions if c.cost_usd is not None]
        for c in got.completions:
            append_row(
                out / ENVELOPES,
                {
                    "id": req.id,
                    "ts": utc_now(),
                    "project": PROJECT,
                    "requested_model": c.requested_model,
                    "envelope": c.envelope,
                },
            )
        append_row(
            out / ROWS,
            {
                "id": req.id,
                "ts": utc_now(),
                "project": PROJECT,
                "requested_model": provider.model,
                "reported_model": got.completions[-1].reported_model,
                "valid": got.draft is not None,
                "repaired": got.repaired,
                "problems": got.problems,
                "fields": fields,
                "matches": matches,
                "cost_usd": round(sum(costs), 6) if costs else None,
                "duration_ms": sum(c.duration_ms or 0 for c in got.completions),
                "calls": got.calls,
            },
        )
        n += 1
    return n


def report(out: Path, calls_file: Path | None = None) -> dict[str, Any]:
    out = Path(out)
    rows = read_rows(out / ROWS)
    costs = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
    fields_total = len(rows) * len(FIELDS)
    fields_correct = sum(sum(bool(v) for v in r["matches"].values()) for r in rows)
    summary = {
        "requests": len(rows),
        "valid_answers": sum(r["valid"] for r in rows),
        "fields_correct": fields_correct,
        "fields_total": fields_total,
        "field_accuracy": round(fields_correct / fields_total, 4) if fields_total else None,
        "requests_fully_correct": sum(all(r["matches"].values()) for r in rows),
        "requests_repaired": sum(r["repaired"] for r in rows),
        "repair_rate": round(sum(r["repaired"] for r in rows) / len(rows), 4) if rows else None,
        "cost_usd_total": round(sum(costs), 6) if costs else None,
        "cost_usd_per_document": round(sum(costs) / len(rows), 6) if costs else None,
        "counted_calls": len(read_rows(calls_file)) if calls_file else None,
        "cost_note": "API-equivalent cost reported by the Claude Code CLI, not money paid",
    }
    (out / SUMMARY_JSON).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    md = ["# live extraction summary", "", "| metric | value |", "|---|---|"]
    md += [f"| {k} | {v} |" for k, v in summary.items()]
    (out / SUMMARY_MD).write_text("\n".join(md) + "\n", encoding="utf-8")
    return summary
