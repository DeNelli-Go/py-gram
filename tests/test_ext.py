import asyncio

import pytest

from pygram import types
from pygram.client import Client
from pygram.ext import (Application, CallbackQueryHandler, CommandHandler, Context, MessageHandler,
                        TypeHandler, filters)


def make_app():
    client = Client("test-ext", api_id=1, api_hash="x", bot_token="1:test", in_memory=True)
    return Application(client)


def message(text=None, chat_id=5, user_id=7, chat_type="private", **kw):
    return types.Update(message=types.Message(
        id=1, date=0, text=text, chat=types.Chat(id=chat_id, type=chat_type),
        from_user=types.Chat(id=user_id, type="private"), **kw))


def callback(data="count:up", chat_id=5, user_id=7):
    return types.Update(callback_query=types.CallbackQuery(
        id=99, from_user=types.Chat(id=user_id, type="private"),
        message=types.Message(id=1, date=0, chat=types.Chat(id=chat_id, type="private")), data=data))


@pytest.mark.asyncio
async def test_command_handler_parses_args():
    app = make_app()
    seen = {}

    async def start(update, context):
        seen["args"] = context.args

    app.add_handler(CommandHandler("start", start))
    await app.process_update(message("/start one two"))
    assert seen["args"] == ["one", "two"]


@pytest.mark.asyncio
async def test_command_handler_ignores_other_text():
    app = make_app()
    called = []

    async def start(update, context):
        called.append(True)

    app.add_handler(CommandHandler("start", start))
    await app.process_update(message("hello"))
    await app.process_update(message("/start@somebot"))
    assert called == [True]


@pytest.mark.asyncio
async def test_message_handler_filters():
    app = make_app()
    got = []

    async def echo(update, context):
        got.append(update.message.text)

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, echo))
    await app.process_update(message("hello"))
    await app.process_update(message("/start"))
    await app.process_update(message(None))
    assert got == ["hello"]


@pytest.mark.asyncio
async def test_group_order_and_first_match():
    app = make_app()
    order = []

    async def first(update, context):
        order.append("first")

    async def second(update, context):
        order.append("second")

    async def other_group(update, context):
        order.append("other")

    app.add_handler(MessageHandler(None, first))
    app.add_handler(MessageHandler(None, second))
    app.add_handler(MessageHandler(None, other_group), group=1)
    await app.process_update(message("hi"))
    assert order == ["first", "other"]


@pytest.mark.asyncio
async def test_callback_pattern():
    app = make_app()
    got = []

    async def press(update, context):
        got.append(update.callback_query.data)

    app.add_handler(CallbackQueryHandler(press, pattern=r"^count:"))
    await app.process_update(callback("count:up"))
    await app.process_update(callback("other"))
    assert got == ["count:up"]


@pytest.mark.asyncio
async def test_error_handler_catches():
    app = make_app()
    caught = []

    async def boom(update, context):
        raise ValueError("bad")

    async def on_error(update, context, exc):
        caught.append(str(exc))

    app.add_error_handler(on_error)
    app.add_handler(MessageHandler(None, boom))
    await app.process_update(message("hi"))
    assert caught == ["bad"]


@pytest.mark.asyncio
async def test_context_state_and_ids():
    app = make_app()
    seen = {}

    async def handler(update, context):
        context.chat_data["seen"] = True
        context.user_data["n"] = context.user_data.get("n", 0) + 1
        seen["chat"] = context.chat_data
        seen["user"] = context.user_data

    app.add_handler(TypeHandler("message", handler))
    await app.process_update(message("hi"))
    await app.process_update(message("again"))
    assert seen["chat"] == {"seen": True}
    assert seen["user"] == {"n": 2}


@pytest.mark.asyncio
async def test_reply_uses_the_client(monkeypatch):
    app = make_app()
    sent = {}

    async def fake_send(chat_id, text, **kwargs):
        sent["chat"] = chat_id
        sent["text"] = text
        sent["reply_to"] = kwargs.get("reply_to_message_id")

    monkeypatch.setattr(app.client, "send_message", fake_send)

    async def handler(update, context):
        await context.reply("pong")

    app.add_handler(MessageHandler(filters.TEXT, handler))
    await app.process_update(message("ping"))
    assert sent == {"chat": 5, "text": "pong", "reply_to": 1}


def test_filters_combine():
    m = types.Message(id=1, date=0, text="hello", chat=types.Chat(id=5, type="private"))
    assert filters.TEXT(m) and filters.PRIVATE(m)
    assert not (filters.TEXT & filters.GROUP)(m)
    assert (filters.TEXT | filters.GROUP)(m)
    assert not (~filters.TEXT)(m)
    assert filters.Regex(r"^hel")(m)
    assert filters.User(7)(types.Message(id=1, date=0, text="x", chat=types.Chat(id=5, type="private"),
                                         from_user=types.Chat(id=7, type="private")))


def test_builder_needs_a_token():
    with pytest.raises(ValueError):
        Application.builder().api_id(1).api_hash("x").build()
