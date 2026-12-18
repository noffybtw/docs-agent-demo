"""Promises of the docs that code cannot keep by itself: one wording, the limits, CI and lock."""

from __future__ import annotations

import re

from conftest import ROOT


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_the_old_not_run_yet_wording_is_gone_and_the_live_run_has_one_spelling():
    for rel in ("README.md", "docs/RESULTS.md", "docs/LIVE.md"):
        text = read(rel).lower()
        for old in ("not run yet", "no live run yet", "nothing ran live", "part 2, not run yet"):
            assert old not in text, (rel, old)
    assert "Live, one run on 2026-12-18" in read("README.md")
    assert read("docs/LIVE.md").startswith("# Live extraction run (run on 2026-12-18)")
    assert "Used: 31 of 40" in read("docs/RESULTS.md")


def test_no_serve_command_is_named_and_the_readme_says_there_is_no_entry_point():
    for path in sorted((ROOT / "src").rglob("*.py")):
        assert "`serve`" not in path.read_text(encoding="utf-8"), path
    assert (
        "No long-running bot or server entry point; handlers and both apps run in-process only."
        in read("README.md")
    )


def test_the_readme_limits_name_the_sum_spellings_that_are_not_read_right():
    text = read("README.md")
    assert "A bare number without a currency is not read as a second sum" in text
    assert "a count right before the word euro (twelve euro pallets) is read as a sum" in text
    decisions = " ".join(read("docs/DECISIONS.md").split())
    for spelling in ("`1.200,50 EUR`", "`1 200,50 EUR`", "`4 800 EUR`", "`12 euro pallets`"):
        assert spelling in decisions


def test_the_lock_pins_only_what_is_installed_and_ci_holds_the_build_environment_to_it():
    pins = {
        m.group(1).lower()
        for m in re.finditer(r"^([A-Za-z0-9_.\-]+)==", read("requirements.lock"), re.M)
    }
    assert "setuptools" in pins and not {"click", "uvicorn"} & pins
    assert "env: { PIP_CONSTRAINT: requirements.lock }" in read(".github/workflows/ci.yml")


def test_the_unix_socket_permission_is_described_as_it_is():
    for rel in ("README.md", "docs/DECISIONS.md"):
        text = " ".join(read(rel).split())
        assert "AF_UNIX at any path" in text and "child processes" in text, rel


def test_decisions_name_the_missing_replay_provider_and_the_env_prefix_rule():
    text = " ".join(read("docs/DECISIONS.md").split())
    assert "No replay provider: the offline numbers come from the scripted fake." in text
    assert "prefixes, not an allow-list" in text
