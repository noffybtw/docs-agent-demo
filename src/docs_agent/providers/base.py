"""Provider types, the stop errors and the scrub applied to everything written to disk."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


class ProviderError(RuntimeError):
    """One call gave no usable reply (timeout or unreadable output, after the retry).
    `completions` holds the replies of the same request received before the failed call."""

    completions: tuple = ()


class StopRun(ProviderError):
    """Stop the whole batch: rows written so far stay, the command exits 1."""


class ProviderDown(StopRun):
    """The CLI cannot start or answered with an error envelope; more calls would be wasted."""


class BudgetExceeded(StopRun):
    """The live-call cap is used up; the call was not made."""


@dataclass(frozen=True)
class Completion:
    text: str
    requested_model: str
    reported_model: str
    cost_usd: float | None
    duration_ms: int | None
    envelope: dict[str, Any] = field(default_factory=dict)


class Provider(Protocol):
    name: str
    model: str

    def complete(
        self, system: str, user: str, kind: str = "call", item: str = ""
    ) -> Completion: ...


# Fixed placeholders for the two per-call ids of the CLI envelope (CONVENTIONS 5.3).
SESSION_PLACEHOLDER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee1"
UUID_PLACEHOLDER = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeee2"
EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
EMAIL_PLACEHOLDER = "<email>"
# `live` refuses to start when one of these is set: paid API key, other tokens, another endpoint
OTHER_AUTH = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
)
# never passed to the CLI child: every name with one of these prefixes (API keys, endpoints,
# cloud routes). The subscription token CLAUDE_CODE_OAUTH_TOKEN is passed on: without it the CLI
# falls back to its own stored login, which may have expired.
CHILD_ENV_DROP_PREFIXES = (
    "ANTHROPIC_",
    "AWS_",
    "CLAUDE_CODE_USE_",
    "GOOGLE_",
    "VERTEX_",
    "CLOUD_ML_",
)


def dropped_from_child(name: str) -> bool:
    return name.startswith(CHILD_ENV_DROP_PREFIXES)


def mask_emails(text: str) -> str:
    """Every e-mail address becomes <email>: the CLI can pass the account address to the model."""
    return EMAIL.sub(EMAIL_PLACEHOLDER, text)


def scrub(value: Any) -> Any:
    """Copy of value with session_id / uuid replaced and every e-mail masked, at any depth."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if k == "session_id" and isinstance(v, str):
                out[k] = SESSION_PLACEHOLDER
            elif k == "uuid" and isinstance(v, str):
                out[k] = UUID_PLACEHOLDER
            else:
                out[mask_emails(k) if isinstance(k, str) else k] = scrub(v)
        return out
    if isinstance(value, list | tuple):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return mask_emails(value)
    return value


def append_row(path: Path, row: dict) -> None:
    """The only way rows reach disk: scrubbed first, one JSON object per line."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(scrub(row), sort_keys=True) + "\n")


def read_rows(path: Path) -> list[dict]:
    path = Path(path)
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def reported_model(envelope: dict, requested: str) -> str:
    """Model that answered, from `modelUsage`; the requested one when it is listed or the map is
    empty (a failed call has an empty `modelUsage`)."""
    usage = envelope.get("modelUsage")
    if not isinstance(usage, dict) or not usage or requested in usage:
        return requested
    return ",".join(sorted(str(k) for k in usage))


def total_cost(envelope: dict) -> float | None:
    """total_cost_usd of the envelope (API-equivalent figure from the CLI, not money paid)."""
    cost = envelope.get("total_cost_usd")
    if isinstance(cost, int | float) and not isinstance(cost, bool):
        return float(cost)
    return None
