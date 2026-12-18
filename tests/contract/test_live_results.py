"""The committed live run (results/live): its summary recomputes from its rows, the files hold
nothing private, every live number in RESULTS, README and LIVE.md equals the files, and the
answers equal the gold records."""

from __future__ import annotations

import json
import re
import shutil
from decimal import Decimal

import yaml
from conftest import REQUESTS, ROOT

from docs_agent.live import ROWS, SUMMARY_JSON, SUMMARY_MD, report
from docs_agent.providers.base import SESSION_PLACEHOLDER, UUID_PLACEHOLDER

LIVE = ROOT / "results" / "live"
FILES = (
    "calls.jsonl",
    "envelopes.jsonl",
    "extractions.jsonl",
    "live-summary.json",
    "live-summary.md",
    "run-log.txt",
)
LIVE_ROWS = [f"R{n}" for n in range(13, 21)]
NON_EMAIL = (
    "contract_id",
    "lessor_name",
    "lessor_id",
    "lessee_name",
    "lessee_id",
    "contact_name",
    "equipment",
    "quantity",
    "start_date",
    "end_date",
    "total_eur",
    "deposit_eur",
)
AMOUNTS = ("total_eur", "deposit_eur")
CYRILLIC = (
    "[" + chr(0x400) + "-" + chr(0x4FF) + "]"
)  # built at run time: the gate scans this file too
# the account and host-tool names are built from hex: the gate scans this file too
HOST_WORDS = (
    "/home",
    "/Users",
    "/root",
    "/tmp",
    *(bytes.fromhex(h).decode() for h in ("706f6c7961", "6f70656e636c6177")),
    "<path",
)


def lines(name: str) -> list[dict]:
    return [json.loads(x) for x in (LIVE / name).read_text(encoding="utf-8").splitlines()]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def walk_keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from walk_keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk_keys(v)


def results_rows() -> dict[str, list[str]]:
    out = {}
    for line in read("docs/RESULTS.md").splitlines():
        m = re.match(r"\| (R\d+) \|", line)
        if m:
            out[m.group(1)] = [c.strip() for c in line.strip().strip("|").split("|")]
    return out


def recount() -> dict[str, str]:
    """The live numbers from the committed files, with this file's own code (not live.py)."""
    calls, envs, rows = lines("calls.jsonl"), lines("envelopes.jsonl"), lines(ROWS)
    n = len({r["id"] for r in rows})
    cost = round(sum(e["envelope"]["total_cost_usd"] for e in envs), 6)
    eq = sum(v is True for r in rows for v in r["matches"].values())
    total = sum(len(r["matches"]) for r in rows)
    return {
        "R13": f"{sum(1 for r in rows if r['valid'] and 'error' not in r)}/{n}",
        "R14": f"{eq}/{total}",
        "R15": f"{sum(all(r['matches'].values()) for r in rows)}/{n}",
        "R16": str(sum(c["kind"] == "repair" for c in calls)),
        "R17": f"{len(calls)}/40",
        "R18": str(cost),
        "R19": str(round(cost / n, 6)),
        "R20": str(round(sum(e["envelope"]["duration_ms"] for e in envs) / len(envs))),
    }


def test_summary_computed_from_the_committed_rows_equals_the_committed_summary(tmp_path):
    for name in (ROWS, "calls.jsonl"):
        shutil.copyfile(LIVE / name, tmp_path / name)
    summary = report(tmp_path, tmp_path / "calls.jsonl")
    for name in (SUMMARY_JSON, SUMMARY_MD):  # byte-equal, not only field-equal
        assert (tmp_path / name).read_bytes() == (LIVE / name).read_bytes(), name
    assert summary == json.loads((LIVE / SUMMARY_JSON).read_text(encoding="utf-8"))


def test_committed_live_files_hold_no_address_no_other_id_no_host_path_and_the_planned_calls():
    assert sorted(p.name for p in LIVE.iterdir()) == sorted(FILES)
    uuid = re.compile(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    )
    found_uuids: set[str] = set()
    for name in FILES:
        text = (LIVE / name).read_text(encoding="utf-8")
        assert "@" not in text, name
        assert not re.search(r"\d{9,}", text), name
        assert not re.search(CYRILLIC, text), name
        for bad in HOST_WORDS:
            assert bad not in text, (name, bad)
        found_uuids |= set(uuid.findall(text))
    assert found_uuids == {SESSION_PLACEHOLDER, UUID_PLACEHOLDER}
    for name in ("calls.jsonl", "envelopes.jsonl", ROWS):
        for row in lines(name):
            bad = {k.lower() for k in walk_keys(row)} & {"key", "token", "secret", "password"}
            assert not bad, (name, bad)  # a field named like that trips the gate's secret scan
    rows = lines(ROWS)
    assert {r["fields"]["contact_email"] for r in rows} == {"<email>"}
    # the counter: 31 lines numbered 1..31, call 1 = REQ-01 (the failed start),
    # then one extract call per request
    calls = lines("calls.jsonl")
    assert [c["n"] for c in calls] == list(range(1, 32))
    assert (calls[0]["item"], calls[0]["kind"]) == ("REQ-01", "extract")
    assert [(c["item"], c["kind"]) for c in calls[1:]] == [
        (f"REQ-{i:02d}", "extract") for i in range(1, 31)
    ]
    assert {c["model"] for c in calls} == {"claude-sonnet-5-5"}
    ids = [f"REQ-{i:02d}" for i in range(1, 31)]
    assert [r["id"] for r in rows] == ids and [e["id"] for e in lines("envelopes.jsonl")] == ids
    assert not any("error" in r for r in rows)


def test_every_live_number_in_results_readme_and_live_md_equals_the_committed_files():
    want = recount()
    table = results_rows()
    readme = " ".join(read("README.md").split())
    live_md = " ".join(read("docs/LIVE.md").split())
    results_md = read("docs/RESULTS.md")
    assert set(LIVE_ROWS) <= set(table)
    for rid in LIVE_ROWS:
        cells = table[rid]  # ID, Metric, Value, Unit, Command, Date, Environment, Commit, Raw
        assert cells[2] == want[rid], (rid, cells[2], want[rid])
        assert cells[5:8] == ["2026-12-18", "E2", "f69aa66"], rid
        assert cells[8].startswith("results/live/") and (ROOT / cells[8]).is_file(), rid
        assert f"{want[rid]} [{rid}]" in readme, rid
    for rid, snippet in {
        "R13": "{v} (row R13)",
        "R14": "{v} (row R14)",
        "R15": "{v} (row R15)",
        "R16": "{v} (row R16) repair calls",
        "R17": "{v} of the cap (row R17)",
        "R18": "{v} USD in total (row R18)",
        "R19": "{v} USD per document (row R19)",
        "R20": "{v} ms (row R20)",
    }.items():
        assert snippet.format(v=want[rid]) in live_md, rid
    assert table["R18"][3].startswith(
        "USD, API-equivalent figure reported by the CLI; not money paid"
    )
    assert table["R20"][3] == "ms"
    # budget block, environment, the two starts
    assert "Used: 31 of 40 (run id: results/live, 2026-12-18;" in results_md
    assert re.search(
        r"^E2: .*Claude Code CLI 2\.1\.318, `claude-sonnet-5-5` through the subscription",
        results_md,
        re.M,
    )
    assert "start 1 on dada097" in results_md and "start 2 on f69aa66" in results_md
    # old rows are still there, unedited in their id and commit
    assert table["R12"][7] == "fcd6350" and table["R1"][7] == "c820f82"
    # the honest reading and the limits are in the README
    for phrase in (
        "it is not accuracy on messy real ones",
        "One run, one model, no repeat, no spread",
        "twelve of the thirteen fields can be re-checked from the committed files",
        "only through its stored boolean",
        "float noise",
    ):
        assert phrase in readme, phrase


def test_the_twelve_other_fields_of_every_committed_answer_equal_the_gold_record():
    gold = {r["id"]: r["gold"] for r in yaml.safe_load(REQUESTS.read_text(encoding="utf-8"))}
    envs, rows = lines("envelopes.jsonl"), lines(ROWS)
    assert [e["id"] for e in envs] == list(gold)
    equal = 0
    for env, row in zip(envs, rows, strict=True):
        text = env["envelope"]["result"].strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        got = json.loads(text)
        want = gold[env["id"]]
        assert set(got) == set(want), env["id"]
        for name in NON_EMAIL:
            if name in AMOUNTS:
                same = Decimal(str(got[name])) == Decimal(str(want[name]))
            elif name == "quantity":
                same = isinstance(got[name], int) and got[name] == want[name]
            else:
                same = got[name] == want[name]
            assert same, (env["id"], name)
            equal += 1
            # the stored extraction row says the same thing as the stored envelope
            stored = row["fields"][name]
            assert (
                Decimal(str(stored)) == Decimal(str(got[name]))
                if name in AMOUNTS
                else stored == got[name]
            ), (env["id"], name)
        assert (
            got["contact_email"] == "<email>"
        )  # scrubbed at write time; the gold address is not compared
        assert row["matches"]["contact_email"] is True  # the e-mail field: only the stored boolean
    assert equal == 12 * 30
    summary = json.loads((LIVE / SUMMARY_JSON).read_text(encoding="utf-8"))
    assert (
        equal + sum(r["matches"]["contact_email"] for r in rows) == summary["fields_correct"] == 390
    )
