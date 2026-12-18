from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from docs_agent.evalset import load_requests
from docs_agent.providers import FakeProvider, ScriptedModel
from docs_agent.simulate import Harness
from docs_agent.webhook import SECRET_ENV

ROOT = Path(__file__).resolve().parents[1]
REQUESTS = ROOT / "evals" / "requests.yaml"
CAPTURED = ROOT / "tests" / "fixtures" / "captured"
TELEGRAM = ROOT / "tests" / "fixtures" / "telegram"
BAD = ROOT / "tests" / "bad_samples"


def fake_secret() -> str:
    """Built at run time; obviously not a real signing secret."""
    return "-".join(["test", "only", "signing", "value", "7f3a"])


def fullwidth(digits: str) -> str:
    """The same digits as fullwidth characters (str.isdigit is true for them, [0-9] is not)."""
    return "".join(chr(0xFF10 + int(d)) for d in digits)


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def signing_secret(monkeypatch):
    monkeypatch.setenv(SECRET_ENV, fake_secret())
    return fake_secret()


@pytest.fixture(scope="session")
def requests():
    return load_requests(REQUESTS)


@pytest.fixture
def gold(requests):
    return requests[0].gold_record()


@pytest.fixture
def make_harness(tmp_path):
    """Harness(script) with a scripted fake model; script = [(request text, [answers])]."""

    def make(script=(), max_rounds: int = 2):
        provider = FakeProvider(ScriptedModel(script))
        return Harness(
            tmp_path / f"h{len(list(tmp_path.iterdir()))}", provider, max_rounds=max_rounds
        )

    return make


def run(coro):
    return asyncio.run(coro)
