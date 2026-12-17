"""fake provider: deterministic replies wrapped in the key structure of a live CLI success envelope.

ENVELOPE follows tests/fixtures/captured/claude-cli-success.synthetic.json key by key (a contract
test compares their key paths and types); every value is invented.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterable

from .base import Completion, reported_model, total_cost

ENVELOPE = {
    "duration_api_ms": 1,
    "stop_reason": "invented-stop",
    "session_id": "c0ffee00-1a1a-4b2b-8c3c-4d4d5e5e6f6f",
    "total_cost_usd": 0.0,
    "usage": {
        "input_tokens": 1,
        "cache_creation_input_tokens": 1,
        "cache_read_input_tokens": 1,
        "output_tokens": 1,
        "output_tokens_details": {"thinking_tokens": 0},
        "server_tool_use": {"web_search_requests": 0, "web_fetch_requests": 0},
        "service_tier": "invented-tier",
        "cache_creation": {"ephemeral_1h_input_tokens": 1, "ephemeral_5m_input_tokens": 0},
        "inference_geo": "invented-geo",
        "iterations": [
            {
                "input_tokens": 1,
                "output_tokens": 1,
                "cache_read_input_tokens": 1,
                "cache_creation_input_tokens": 1,
                "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 1},
                "type": "invented-iteration",
            }
        ],
        "speed": "invented-speed",
        "fallback_credit": None,
    },
    "modelUsage": {},
    "permission_denials": [],
    "terminal_reason": "invented-reason",
    "fast_mode_state": "invented-state",
    "fast_mode_disabled_reason": "invented-reason",
    "subagent_stats": {
        "spawned": 0,
        "requested": {"background": 0, "foreground": 0, "unset": 0},
        "started_in_background": 0,
        "max_depth": 0,
        "spawned_by_subagents": 0,
        "completed": 0,
        "failed": 0,
        "killed": {"parent": 0, "user": 0, "system": 0},
        "refused": {"depth_limit": 0, "concurrency_limit": 0, "budget": 0},
        "by_type": {},
    },
    "safety_stops": 0,
    "is_error": False,
    "num_turns": 1,
    "subtype": "success",
    "api_error_status": None,
    "result": "",
    "ttft_ms": 1,
    "type": "result",
    "duration_ms": 1,
    "uuid": "c0ffee00-7a7a-4b8b-8c9c-aaaabbbbcccc",
    "ttft_stream_ms": 1,
    "time_to_request_ms": 1,
    "first_content_frame_ms": 1,
    "queued_turn_count": 0,
    "result_index": 0,
}


def model_usage_entry(model: str, input_tokens: int, output_tokens: int) -> dict:
    return {
        "inputTokens": input_tokens,
        "outputTokens": output_tokens,
        "cacheReadInputTokens": 1,
        "cacheCreationInputTokens": 1,
        "webSearchRequests": 0,
        "costUSD": 0.0,
        "contextWindow": 1,
        "maxOutputTokens": 1,
        "thinkingTokens": 0,
        "cacheCreationEphemeral5mInputTokens": 0,
        "cacheCreationEphemeral1hInputTokens": 1,
        "canonicalModel": model,
        "provider": "invented-provider",
        "costBasis": "invented-basis",
    }


EMPTY_ANSWER = "{}"


class ScriptedModel:
    """Scripted answers keyed by request text: the n-th call whose prompt holds that text gets
    the n-th answer (the last one repeats). Unknown text gets an empty JSON object."""

    def __init__(self, scripts: Iterable[tuple[str, list[str]]] = ()):
        self.scripts: list[tuple[str, list[str]]] = [(t, list(a)) for t, a in scripts]
        self.seen: dict[str, int] = {}

    def add(self, text: str, answers: list[str]) -> None:
        self.scripts.append((text, list(answers)))

    def __call__(self, system: str, user: str) -> str:
        best = None
        for text, answers in self.scripts:
            if json.dumps(text) in user and (best is None or len(text) > len(best[0])):
                best = (text, answers)
        if best is None:
            return EMPTY_ANSWER
        text, answers = best
        n = self.seen.get(text, 0)
        self.seen[text] = n + 1
        return answers[min(n, len(answers) - 1)]


class FakeProvider:
    """Calls respond(system, user) and returns its text; cost 0, no process, no network."""

    name = "fake"

    def __init__(self, respond: Callable[[str, str], str], model: str = "fake-model"):
        self.respond = respond
        self.model = model
        self.calls: list[tuple[str, str, str]] = []

    def complete(self, system: str, user: str, kind: str = "call", item: str = "") -> Completion:
        self.calls.append((kind, item, user))
        text = self.respond(system, user)
        env = copy.deepcopy(ENVELOPE)
        env["result"] = text
        env["usage"]["input_tokens"] = len(user.split())
        env["usage"]["output_tokens"] = len(text.split())
        env["modelUsage"] = {
            self.model: model_usage_entry(self.model, len(user.split()), len(text.split()))
        }
        return Completion(
            text, self.model, reported_model(env, self.model), total_cost(env), 0, env
        )
