"""Part 2 (live): field-level extraction accuracy on the synthetic requests through the CLI.

One extraction call per request, a schema-repair call for an invalid answer while repairs are
left (default ten; the repairs used are the `repair` lines of the counter file, which are written
before each start), every call counted against the cap in the counter file. Rows are append-only.
Resumable: a request whose last row is an answer is skipped; a request whose last row is an error
row is tried again (new counted starts under the same cap). Two requests in a row that end without
a usable reply stop the batch (StopRun), so one systematic CLI problem cannot use up the cap. The
comparison with the gold record happens in memory, before anything is written; the stored row
holds the per-field verdicts and the extracted values with every e-mail masked (the scrub of
append_row), so the report is computed from stored rows only (the last row per request).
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


def _repairs_used(calls_file: Path | None, rows: list[dict]) -> int:
    if calls_file is None:
        return sum(r["repaired"] for r in rows)
    return sum(c.get("kind") == "repair" for c in read_rows(calls_file))


def _last_rows(rows: list[dict]) -> dict[str, dict]:
    last: dict[str, dict] = {}
    for r in rows:
        last[r["id"]] = r
    return last


def _write_envelopes(out: Path, req_id: str, completions) -> None:
    for c in completions:
        append_row(
            out / ENVELOPES,
            {
                "id": req_id,
                "ts": utc_now(),
                "project": PROJECT,
                "requested_model": c.requested_model,
                "envelope": c.envelope,
            },
        )


def _cost(completions) -> float | None:
    costs = [c.cost_usd for c in completions if c.cost_usd is not None]
    return round(sum(costs), 6) if costs else None


def run_live(
    requests: list[EvalRequest],
    provider: Provider,
    out: Path,
    max_repairs: int = MAX_REPAIRS,
    calls_file: Path | None = None,
) -> int:
    out = Path(out)
    if calls_file is None and getattr(provider, "budget", None) is not None:
        calls_file = provider.budget.path
    rows = read_rows(out / ROWS)
    done = {i for i, r in _last_rows(rows).items() if "error" not in r}
    errors_in_a_row = 0
    n = 0
    for req in requests:
        if req.id in done:
            continue
        repairs = _repairs_used(calls_file, read_rows(out / ROWS))
        try:
            got = extract(provider, req.text, req.id, allow_repair=repairs < max_repairs)
        except StopRun:
            raise
        except ProviderError as exc:
            received = list(exc.completions)
            _write_envelopes(out, req.id, received)
            repair_lines = [
                c
                for c in (read_rows(calls_file) if calls_file else [])
                if c.get("kind") == "repair" and c.get("item") == req.id
            ]
            append_row(
                out / ROWS,
                {
                    "id": req.id,
                    "ts": utc_now(),
                    "project": PROJECT,
                    "requested_model": provider.model,
                    "error": str(exc),
                    "valid": False,
                    "repaired": bool(repair_lines),
                    "fields": {},
                    "matches": dict.fromkeys(FIELDS, False),
                    "cost_usd": _cost(received),
                    "duration_ms": sum(c.duration_ms or 0 for c in received) or None,
                    "calls": None,
                },
            )
            n += 1
            errors_in_a_row += 1
            if errors_in_a_row >= 2:
                raise StopRun(
                    "two requests in a row ended without a usable reply from the CLI "
                    f"(last: {req.id}); rows kept, RESUME tries them again"
                ) from None
            continue
        errors_in_a_row = 0
        fields = to_json_fields(got.draft.known()) if got.draft is not None else {}
        matches = field_matches(fields, req.gold_record())
        _write_envelopes(out, req.id, got.completions)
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
                "cost_usd": _cost(got.completions),
                "duration_ms": sum(c.duration_ms or 0 for c in got.completions),
                "calls": got.calls,
            },
        )
        n += 1
    return n


def report(out: Path, calls_file: Path | None = None) -> dict[str, Any]:
    """Summary from the stored rows: the last row per request counts; requests whose last row is
    an error row are their own line and stay out of the field accuracy denominator."""
    out = Path(out)
    all_rows = read_rows(out / ROWS)
    last = list(_last_rows(all_rows).values())
    answered = [r for r in last if "error" not in r]
    costs = [r["cost_usd"] for r in all_rows if r["cost_usd"] is not None]
    fields_total = len(answered) * len(FIELDS)
    fields_correct = sum(sum(bool(v) for v in r["matches"].values()) for r in answered)
    repaired = sum(r["repaired"] for r in last)
    calls = read_rows(calls_file) if calls_file else None
    summary = {
        "requests": len(last),
        "requests_with_error": len(last) - len(answered),
        "valid_answers": sum(r["valid"] for r in answered),
        "fields_correct": fields_correct,
        "fields_total": fields_total,
        "field_accuracy": round(fields_correct / fields_total, 4) if fields_total else None,
        "requests_fully_correct": sum(all(r["matches"].values()) for r in answered),
        "requests_repaired": repaired,
        "repair_rate": round(repaired / len(last), 4) if last else None,
        "cost_usd_total": round(sum(costs), 6) if costs else None,
        "cost_usd_per_document": round(sum(costs) / len(answered), 6)
        if costs and answered
        else None,
        "counted_calls": len(calls) if calls is not None else None,
        "repair_calls": None if calls is None else sum(c.get("kind") == "repair" for c in calls),
        "cost_note": "API-equivalent cost reported by the Claude Code CLI, not money paid",
    }
    (out / SUMMARY_JSON).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    md = ["# live extraction summary", "", "| metric | value |", "|---|---|"]
    md += [f"| {k} | {v} |" for k, v in summary.items()]
    (out / SUMMARY_MD).write_text("\n".join(md) + "\n", encoding="utf-8")
    return summary
