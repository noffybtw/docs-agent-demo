"""A fake Telegram Bot API session: a subclass of aiogram's own `BaseSession` that records
every outgoing method call and answers it locally, so a `Bot` with an obviously fake token can
run real handlers with no network and no bot token.

Self-contained on purpose (aiogram imports only), so another bot can copy this file as is.
Answers are built in the Bot API response shape and parsed by aiogram's own `check_response`,
so the handler gets the same `Message` objects a real call would return. The shape follows the
aiogram 3.34.0 types (docs-based), it was not captured from Telegram.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncGenerator
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import InputFile, Message


def fake_token() -> str:
    """A token that passes aiogram's format check and is obviously not a real one."""
    return ":".join(["42", "fake-token-not-a-real-bot"])


class FakeSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[dict[str, Any]] = []
        self._message_id = 0
        self.closed = False

    async def close(self) -> None:
        self.closed = True

    def _record(self, method: TelegramMethod[Any]) -> dict[str, Any]:
        entry: dict[str, Any] = {"method": method.__api_method__}
        for name in type(method).model_fields:
            value = getattr(method, name)
            if value is None or type(value).__name__ == "Default":
                continue
            if isinstance(value, InputFile):
                data = getattr(value, "data", b"")
                entry[name] = {
                    "filename": value.filename,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
                entry[name + "_bytes"] = data
            else:
                entry[name] = value
        self.calls.append(entry)
        return entry

    def _message(self, bot: Bot, entry: dict[str, Any]) -> dict[str, Any]:
        self._message_id += 1
        msg: dict[str, Any] = {
            "message_id": self._message_id,
            "date": 0,
            "chat": {"id": entry.get("chat_id"), "type": "private"},
            "from": {"id": bot.id, "is_bot": True, "first_name": "Docs agent"},
        }
        if "text" in entry:
            msg["text"] = entry["text"]
        if "document" in entry:
            doc = entry["document"]
            msg["document"] = {
                "file_id": f"fake-file-{self._message_id}",
                "file_unique_id": f"fake-unique-{self._message_id}",
                "file_name": doc["filename"],
                "file_size": doc["size"],
            }
            if "caption" in entry:
                msg["caption"] = entry["caption"]
        return msg

    async def make_request(
        self, bot: Bot, method: TelegramMethod[TelegramType], timeout: int | None = None
    ) -> TelegramType:
        entry = self._record(method)
        returning = method.__returning__
        if returning is Message:
            result: Any = self._message(bot, entry)
        elif returning is bool:
            result = True
        else:
            raise NotImplementedError(f"fake session does not answer {method.__api_method__}")
        content = json.dumps({"ok": True, "result": result})
        return self.check_response(bot, method, 200, content).result

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        raise NotImplementedError("fake session does not download files")
        yield b""  # pragma: no cover

    def sent(self, method: str | None = None, chat_id: int | None = None) -> list[dict[str, Any]]:
        return [
            c
            for c in self.calls
            if (method is None or c["method"] == method)
            and (chat_id is None or c.get("chat_id") == chat_id)
        ]

    def texts(self, chat_id: int | None = None) -> list[str]:
        return [c["text"] for c in self.sent("sendMessage", chat_id)]
