from __future__ import annotations

import json
import subprocess

import pytest
from conftest import BAD, CAPTURED, load_json

from docs_agent.providers import (
    OTHER_AUTH,
    CallBudget,
    ClaudeCliProvider,
    ProviderDown,
    ProviderError,
)
from docs_agent.providers.fake import ENVELOPE


class Runner:
    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        out = self.outputs.pop(0)
        if isinstance(out, BaseException):
            raise out
        return subprocess.CompletedProcess(argv, 0, out, "")


def provider(tmp_path, runner, cap=5):
    return ClaudeCliProvider(
        CallBudget(tmp_path / "calls.jsonl", cap),
        runner=runner,
        workdir_factory=lambda: str(tmp_path),
    )


def paths(v, p="$"):
    if isinstance(v, dict):
        out = [(p, "dict")]
        for k, x in v.items():
            out += paths(x, f"{p}.{k}")
        return out
    if isinstance(v, list):
        return [(p, "list")] + [y for i, x in enumerate(v) for y in paths(x, f"{p}[{i}]")]
    return [(p, type(v).__name__)]


def test_fake_envelope_has_the_key_structure_of_the_synthetic_success_fixture():
    fixture = load_json(CAPTURED / "claude-cli-success.synthetic.json")
    fixture["modelUsage"] = {}
    fixture["usage"]["iterations"][0]["type"] = "x"

    def norm(v):
        return [(p, "number" if t in ("int", "float") else t) for p, t in paths(v)]

    assert norm(ENVELOPE) == norm(fixture)


def test_the_command_line_has_no_tools_no_settings_and_the_prompt_on_stdin(tmp_path):
    env = load_json(CAPTURED / "claude-cli-success.synthetic.json")
    run = Runner(json.dumps(env))
    done = provider(tmp_path, run).complete("SYS", "USER", "extract", "REQ-01")
    argv, kw = run.calls[0]
    assert argv[:3] == ["claude", "-p", "--output-format"] and argv[argv.index("--tools") + 1] == ""
    for flag in (
        "--strict-mcp-config",
        "--restricted",
        "--safe-mode",
        "--disable-slash-commands",
        "--no-session-persistence",
    ):
        assert flag in argv
    assert argv[-4:] == ["--model", "claude-sonnet-5-5", "--system-prompt", "SYS"]
    assert kw["input"] == "USER" and kw["cwd"] == str(tmp_path)
    assert done.reported_model == "claude-sonnet-5-5" and done.cost_usd == env["total_cost_usd"]


def test_the_child_environment_holds_no_api_key_or_other_endpoint(tmp_path, monkeypatch):
    for name in OTHER_AUTH:
        monkeypatch.setenv(name, "x")
    run = Runner(json.dumps(load_json(CAPTURED / "claude-cli-success.synthetic.json")))
    provider(tmp_path, run).complete("S", "U")
    assert not set(OTHER_AUTH) & set(run.calls[0][1]["env"])


def test_an_error_envelope_stops_without_a_retry(tmp_path):
    run = Runner(json.dumps(load_json(CAPTURED / "claude-cli-error-auth.json")), "unused")
    with pytest.raises(ProviderDown):
        provider(tmp_path, run).complete("S", "U")
    assert len(run.calls) == 1


def test_bad_sample_truncated_json_is_retried_once_then_fails(tmp_path):
    truncated = (BAD / "claude_cli_truncated.json").read_text()
    run = Runner(truncated, truncated)
    p = provider(tmp_path, run)
    with pytest.raises(ProviderError, match="no valid reply"):
        p.complete("S", "U", "extract", "REQ-01")
    assert [json.loads(x)["kind"] for x in (tmp_path / "calls.jsonl").read_text().splitlines()] == [
        "extract",
        "retry",
    ]


def test_a_timeout_counts_and_a_missing_binary_stops(tmp_path):
    ok = json.dumps(load_json(CAPTURED / "claude-cli-success.synthetic.json"))
    p = provider(tmp_path, Runner(subprocess.TimeoutExpired("claude", 1), ok))
    assert p.complete("S", "U").text
    assert p.budget.used() == 2
    with pytest.raises(ProviderDown, match="cannot start"):
        provider(tmp_path, Runner(FileNotFoundError())).complete("S", "U")


def test_the_child_environment_drops_every_auth_prefix_and_keeps_the_subscription_token(
    tmp_path, monkeypatch
):
    names = (
        "CLAUDE_CODE_USE_FOUNDRY",
        "AWS_BEARER_TOKEN_BEDROCK",
        "ANTHROPIC_FOUNDRY_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "VERTEX_REGION_CLAUDE",
        "CLOUD_ML_REGION",
    )
    for name in names:
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("LANG", "C.UTF-8")
    # without the token the CLI falls back to its own stored login (the first live start failed so)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "subscription")
    run = Runner(json.dumps(load_json(CAPTURED / "claude-cli-success.synthetic.json")))
    provider(tmp_path, run).complete("S", "U")
    env = run.calls[0][1]["env"]
    assert not set(names) & set(env) and env["LANG"] == "C.UTF-8"
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "subscription"


def test_an_error_envelope_stops_and_names_its_reason_without_an_address(tmp_path):
    envelope = load_json(CAPTURED / "claude-cli-success.synthetic.json")
    envelope.update(is_error=True, result="Failed to authenticate for someone@example.com")
    with pytest.raises(ProviderDown, match="Failed to authenticate for <email>"):
        provider(tmp_path, Runner(json.dumps(envelope))).complete("S", "U")


def test_a_non_zero_exit_with_empty_stdout_stops_without_a_retry(tmp_path):
    def runner(argv, **kw):
        return subprocess.CompletedProcess(argv, 3, "", "boom")

    p = provider(tmp_path, runner)
    with pytest.raises(ProviderDown, match="exited with code 3"):
        p.complete("S", "U")
    assert p.budget.used() == 1
