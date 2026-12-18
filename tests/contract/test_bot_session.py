from __future__ import annotations

import json

import pytest
from aiogram import Bot
from aiogram.types import BufferedInputFile, Message, Update
from aiogram.utils.token import validate_token
from conftest import TELEGRAM, load_json, run

from docs_agent.bot.fake_session import FakeSession, fake_token
from docs_agent.bot.updates import text_update


def test_the_fake_token_passes_aiogram_but_is_obviously_fake():
    token = fake_token()
    assert validate_token(token) and token.startswith("42:") and "fake" in token


def test_the_fake_session_records_calls_and_answers_in_the_bot_api_shape():
    session = FakeSession()
    bot = Bot(fake_token(), session=session)

    async def go():
        m = await bot.send_message(4101, "hello")
        d = await bot.send_document(4101, BufferedInputFile(b"%PDF", filename="a.pdf"), caption="c")
        return m, d

    m, d = run(go())
    assert isinstance(m, Message) and m.text == "hello" and m.chat.id == 4101
    assert d.document.file_name == "a.pdf" and d.document.file_size == 4
    assert [c["method"] for c in session.calls] == ["sendMessage", "sendDocument"]
    assert session.calls[1]["document"]["filename"] == "a.pdf"
    assert session.texts(4101) == ["hello"]


def test_a_method_the_fake_cannot_answer_fails_loudly():
    bot = Bot(fake_token(), session=FakeSession())
    with pytest.raises(NotImplementedError, match="getMe"):
        run(bot.get_me())


@pytest.mark.parametrize("name, text", [("message-text", None), ("command-start", "/start")])
def test_update_builders_give_the_fixture_shape(name, text):
    fixture = load_json(TELEGRAM / f"{name}.json")
    msg = fixture["message"]
    built = text_update(
        fixture["update_id"],
        msg["chat"]["id"],
        msg["from"]["id"],
        text or msg["text"],
        date=msg["date"],
    )
    assert json.dumps(built, sort_keys=True) == json.dumps(fixture, sort_keys=True)
    update = Update.model_validate(built, context={"bot": Bot(fake_token(), session=FakeSession())})
    assert update.message.text == msg["text"]


def test_every_telegram_fixture_says_it_is_docs_based():
    metas = sorted(TELEGRAM.glob("*.meta.json"))
    assert len(metas) == 2
    for meta in metas:
        assert load_json(meta)["origin"] == (
            "shape from aiogram 3.34.0 types (docs-based), not captured from Telegram"
        )


def test_private_chat_fixtures_use_one_id_for_the_chat_and_the_user():
    for path in sorted(TELEGRAM.glob("*.json")):
        if path.name.endswith(".meta.json"):
            continue
        msg = load_json(path)["message"]
        assert msg["chat"]["type"] == "private" and msg["chat"]["id"] == msg["from"]["id"], path
