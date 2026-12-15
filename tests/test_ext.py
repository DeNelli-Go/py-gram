import asyncio

import pytest

from pygram import types
from pygram.client import Client
from pygram.ext import (Application, CallbackQueryHandler, CommandHandler, Context, ConversationHandler,
                        MessageHandler, TypeHandler, filters)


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


@pytest.mark.asyncio
async def test_help_text_lists_commands_with_their_descriptions():
    app = make_app()
    app.add_handler(CommandHandler("start", lambda u, c: None, description="Say hello"))
    app.add_handler(CommandHandler(["echo", "say"], lambda u, c: None, description="Repeat text"))
    app.add_handler(CommandHandler("quiet", lambda u, c: None))
    app.add_help_handler(header="Demo bot")
    assert app.help_text("Demo bot").splitlines() == [
        "Demo bot",
        "/start - Say hello",
        "/echo - Repeat text",
        "/say - Repeat text",
        "/quiet",
        "/help - Show this help",
    ]


@pytest.mark.asyncio
async def test_help_handler_answers_with_the_command_list(monkeypatch):
    app = make_app()
    sent = {}

    async def fake_send(chat_id, text, **kwargs):
        sent["text"] = text

    monkeypatch.setattr(app.client, "send_message", fake_send)
    app.add_handler(CommandHandler("start", lambda u, c: None, description="Say hello"))
    app.add_help_handler()
    await app.process_update(message("/help"))
    assert sent["text"].splitlines() == ["/start - Say hello", "/help - Show this help"]


@pytest.mark.asyncio
async def test_help_reaches_into_a_conversation(monkeypatch):
    app = make_app()
    sent = {}

    async def fake_send(chat_id, text, **kwargs):
        sent["text"] = text

    monkeypatch.setattr(app.client, "send_message", fake_send)

    async def entry(update, context):
        return "name"

    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("signup", entry, description="Sign up")],
        states={"name": [MessageHandler(filters.TEXT, lambda u, c: None)]},
        fallbacks=[CommandHandler("cancel", lambda u, c: None, description="Stop")]))
    app.add_help_handler()
    await app.process_update(message("/help"))
    assert sent["text"].splitlines() == ["/signup - Sign up", "/cancel - Stop", "/help - Show this help"]


def test_deep_link_payload_is_read_from_a_start_command():
    payload = filters.start_payload(types.Message(id=1, date=0, text="/start ref42",
                                                  chat=types.Chat(id=5, type="private")))
    assert payload == "ref42"
    assert filters.start_payload(types.Message(id=1, date=0, text="/start",
                                               chat=types.Chat(id=5, type="private"))) is None
    assert filters.start_payload(types.Message(id=1, date=0, text="/startled",
                                               chat=types.Chat(id=5, type="private"))) is None


@pytest.mark.asyncio
async def test_deep_link_filter_and_context_payload():
    app = make_app()
    seen = {}

    async def opened(update, context):
        seen["payload"] = context.start_payload

    app.add_handler(MessageHandler(filters.DEEP_LINK, opened))
    await app.process_update(message("/start promo"))
    await app.process_update(message("/start"))
    assert seen == {"payload": "promo"}


@pytest.mark.asyncio
async def test_the_bot_does_not_answer_its_own_message():
    app = make_app()
    seen = []

    async def echo(update, context):
        seen.append(update.message.text)

    app.add_handler(MessageHandler(filters.TEXT, echo))
    own = message("Usage: /echo <text>")
    own.message.out = True
    await app.process_update(own)
    await app.process_update(message("hello"))
    assert seen == ["hello"]


@pytest.mark.asyncio
async def test_own_messages_can_be_handled_when_asked_for():
    app = make_app()
    app.handle_own_messages = True
    seen = []

    async def echo(update, context):
        seen.append(update.message.text)

    app.add_handler(MessageHandler(filters.TEXT, echo))
    own = message("hello")
    own.message.out = True
    await app.process_update(own)
    assert seen == ["hello"]
