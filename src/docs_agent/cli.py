"""Command line. Offline by default: `python -m docs_agent demo` needs no token and no network.

Exit codes: 0 done, 1 a run failed or a check did not hold, 2 bad usage or bad input.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from pydantic import ValidationError

from . import render_docx, render_pdf
from .evalset import load_requests
from .providers import OTHER_AUTH, CallBudget, ClaudeCliProvider, StopRun
from .providers.budget import HARD_CAP

REQUESTS = Path("evals/requests.yaml")


def _requests(path: Path):
    try:
        return load_requests(path)
    except (OSError, ValueError, ValidationError) as exc:
        first = str(exc).splitlines()[0]
        raise SystemExit(f"cannot read {path}: {first}") from None


def cmd_simulate(args) -> int:
    from .simulate import ensure_secret, simulate

    _requests(args.requests)
    how = ensure_secret()
    summary = simulate(args.requests, args.out)
    print(f"signing secret: {how}")
    print(
        f"requests {summary['requests']}, signed {summary['signed']}, fields correct "
        f"{summary['fields_correct']}/{summary['fields_total']}"
    )
    print(f"simulate output written to {args.out}")
    return 0 if summary["signed"] == summary["requests"] else 1


def cmd_bad_samples(args) -> int:
    from .simulate import bad_samples, ensure_secret

    ensure_secret()
    rows = bad_samples(args.out)
    for r in rows:
        print(f"{'PASS' if r['passed'] else 'FAIL'} {r['sample']}: {r['observed']}")
    print(f"bad-sample table written to {args.out / 'bad-samples.md'}")
    return 0 if all(r["passed"] for r in rows) else 1


def cmd_demo(args) -> int:
    rc = cmd_simulate(argparse.Namespace(requests=args.requests, out=args.out / "simulate"))
    rc2 = cmd_bad_samples(argparse.Namespace(out=args.out / "bad-samples"))
    return rc or rc2


def cmd_sample_page(args) -> int:
    record = _requests(args.requests)[0].gold_record()
    work = Path(tempfile.mkdtemp(prefix="docs-agent-page-"))
    pdf = render_pdf.render(record, work / "agreement.pdf")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_pdf.page_svg(pdf), encoding="utf-8")
    print(f"first page of {record.contract_id} written to {args.out}")
    return 0


def cmd_make_template(args) -> int:
    print(f"template written to {render_docx.build_template(args.out)}")
    return 0


def _refuse_other_auth() -> str | None:
    for name in OTHER_AUTH:
        if name in os.environ:
            return f"{name} is set: refusing (the live run uses the CLI login only)"
    return None


def cmd_live(args) -> int:
    from .live import run_live

    refused = _refuse_other_auth()
    if refused:
        print(refused, file=sys.stderr)
        return 2
    requests = _requests(args.requests)
    try:
        budget = CallBudget(args.calls, args.budget)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    provider = ClaudeCliProvider(budget, model=args.model)
    try:
        n = run_live(requests, provider, args.out, args.max_repairs, args.calls)
    except StopRun as exc:
        print(f"live run stopped: {exc}", file=sys.stderr)
        return 1
    print(f"{n} request(s) extracted now; counted calls {budget.used()} of {args.budget}")
    return 0


def cmd_live_report(args) -> int:
    from .live import report

    summary = report(args.out, args.calls)
    for k, v in summary.items():
        print(f"{k}: {v}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docs_agent")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("demo", help="simulate + bad samples, offline, fake provider")
    p.add_argument("--requests", type=Path, default=REQUESTS)
    p.add_argument("--out", type=Path, default=Path("results/tmp/demo"))
    p.set_defaults(fn=cmd_demo)
    p = sub.add_parser("simulate", help="every request of the eval file through the bot, offline")
    p.add_argument("--requests", type=Path, default=REQUESTS)
    p.add_argument("--out", type=Path, default=Path("results/tmp/simulate"))
    p.set_defaults(fn=cmd_simulate)
    p = sub.add_parser("bad-samples", help="the four bad samples, offline")
    p.add_argument("--out", type=Path, default=Path("results/tmp/bad-samples"))
    p.set_defaults(fn=cmd_bad_samples)
    p = sub.add_parser("sample-page", help="first PDF page of the first request as SVG")
    p.add_argument("--requests", type=Path, default=REQUESTS)
    p.add_argument("--out", type=Path, default=Path("docs/sample-page.svg"))
    p.set_defaults(fn=cmd_sample_page)
    p = sub.add_parser("make-template", help="write the DOCX template")
    p.add_argument("--out", type=Path, default=Path("results/tmp/" + render_docx.TEMPLATE_NAME))
    p.set_defaults(fn=cmd_make_template)
    p = sub.add_parser("live", help="part 2: extraction through the claude CLI (counted)")
    p.add_argument("--requests", type=Path, default=REQUESTS)
    p.add_argument("--model", default="claude-sonnet-5-5")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--calls", type=Path, required=True)
    p.add_argument("--budget", type=int, default=0, help=f"cap of counted calls (max {HARD_CAP})")
    p.add_argument("--max-repairs", type=int, default=10)
    p.set_defaults(fn=cmd_live)
    p = sub.add_parser("live-report", help="part 2: numbers from the stored rows")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--calls", type=Path)
    p.set_defaults(fn=cmd_live_report)
    args = parser.parse_args(argv)
    try:
        return args.fn(args)
    except SystemExit as exc:
        if isinstance(exc.code, str):
            print(exc.code, file=sys.stderr)
            return 2
        raise
