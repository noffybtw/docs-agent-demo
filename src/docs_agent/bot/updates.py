"""Incoming Updates in the Bot API shape (as the aiogram 3.34.0 types define it; docs-based, not
captured from Telegram). The tests compare these builders with tests/fixtures/telegram/."""

from __future__ import annotations

from typing import Any


def text_update(
    update_id: int,
    chat_id: int,
    user_id: int,
    text: str,
    date: int = 0,
    first_name: str = "Manager",
) -> dict[str, Any]:
    message: dict[str, Any] = {
        "message_id": update_id,
        "from": {"id": user_id, "is_bot": False, "first_name": first_name, "language_code": "en"},
        "chat": {"id": chat_id, "first_name": first_name, "type": "private"},
        "date": date,
        "text": text,
    }
    if text.startswith("/"):
        command = text.split()[0]
        message["entities"] = [{"offset": 0, "length": len(command), "type": "bot_command"}]
    return {"update_id": update_id, "message": message}
