import pytest

from pygram import types
from pygram.client import Client
from pygram.ext import (END, Application, CommandHandler, Conversation, ConversationHandler,
                        MessageHandler, filters)


def make_app():
    client = Client("test-conversation", api_id=1, api_hash="x", bot_token="1:test", in_memory=True)
    return Application(client)


def message(text=None, chat_id=5, user_id=7):
    return types.Update(message=types.Message(
        id=1, date=0, text=text, chat=types.Chat(id=chat_id, type="private"),
        from_user=types.Chat(id=user_id, type="private")))


def signup(calls, start_state="name"):
    async def ask_name(update, context):
        calls.append("ask")
        return start_state

    async def save_name(update, context):
        calls.append(f"name:{update.message.text}")
        context.conversation.data["name"] = update.message.text
        return "city"

    async def save_city(update, context):
        calls.append(f"city:{update.message.text}")
        context.conversation.data["city"] = update.message.text
        return END

    async def cancel(update, context):
        calls.append("cancel")
        return END

    return ConversationHandler(
        entry_points=[CommandHandler("signup", ask_name)],
        states={"name": [MessageHandler(filters.TEXT & ~filters.COMMAND, save_name)],
                "city": [MessageHandler(filters.TEXT & ~filters.COMMAND, save_city)]},
        fallbacks=[CommandHandler("cancel", cancel)],
    )


@pytest.mark.asyncio
async def test_steps_walk_from_entry_to_end():
    app = make_app()
    calls = []
    handler = signup(calls)
    app.add_handler(handler)
    await app.process_update(message("/signup"))
    assert handler.conversations["conversation:5"].state == "name"
    await app.process_update(message("Nelli"))
    assert handler.conversations["conversation:5"].state == "city"
    await app.process_update(message("Kondotty"))
    assert handler.conversations == {}
    assert calls == ["ask", "name:Nelli", "city:Kondotty"]


@pytest.mark.asyncio
async def test_data_outlives_the_step_that_wrote_it():
    app = make_app()
    calls = []
    handler = signup(calls)
    app.add_handler(handler)
    await app.process_update(message("/signup"))
    await app.process_update(message("Nelli"))
    assert handler.conversations["conversation:5"].data == {"name": "Nelli"}


@pytest.mark.asyncio
async def test_a_fallback_ends_the_conversation():
    app = make_app()
    calls = []
    handler = signup(calls)
    app.add_handler(handler)
    await app.process_update(message("/signup"))
    await app.process_update(message("/cancel"))
    assert handler.conversations == {}
    assert calls == ["ask", "cancel"]
    await app.process_update(message("later"))
    assert calls == ["ask", "cancel"]


@pytest.mark.asyncio
async def test_other_chats_keep_their_own_conversation():
    app = make_app()
    calls = []
    handler = signup(calls)
    app.add_handler(handler)
    await app.process_update(message("/signup", chat_id=5))
    await app.process_update(message("/signup", chat_id=6))
    await app.process_update(message("Nelli", chat_id=6))
    assert handler.conversations["conversation:5"].state == "name"
    assert handler.conversations["conversation:6"].state == "city"
    assert handler.conversations["conversation:6"].data == {"name": "Nelli"}


@pytest.mark.asyncio
async def test_per_user_keeps_two_people_in_one_chat_apart():
    app = make_app()
    calls = []
    handler = signup(calls)
    handler.per_user = True
    app.add_handler(handler)
    await app.process_update(message("/signup", user_id=7))
    await app.process_update(message("/signup", user_id=8))
    await app.process_update(message("Nelli", user_id=8))
    assert handler.conversations["conversation:5:7"].state == "name"
    assert handler.conversations["conversation:5:8"].state == "city"


@pytest.mark.asyncio
async def test_a_message_before_the_entry_point_starts_nothing():
    app = make_app()
    calls = []
    handler = signup(calls)
    app.add_handler(handler)
    await app.process_update(message("hello"))
    assert handler.conversations == {} and calls == []


@pytest.mark.asyncio
async def test_an_entry_point_that_returns_nothing_opens_no_conversation():
    app = make_app()
    calls = []

    async def once(update, context):
        calls.append("once")

    handler = ConversationHandler(entry_points=[CommandHandler("once", once)], states={"x": []})
    app.add_handler(handler)
    await app.process_update(message("/once"))
    assert handler.conversations == {} and calls == ["once"]


@pytest.mark.asyncio
async def test_an_unknown_state_is_reported_to_the_error_handler():
    app = make_app()
    caught = []

    async def stray(update, context):
        return "nowhere"

    async def on_error(update, context, exc):
        caught.append(str(exc))

    handler = ConversationHandler(entry_points=[CommandHandler("go", stray)], states={"name": []})
    app.add_error_handler(on_error)
    app.add_handler(handler)
    await app.process_update(message("/go"))
    assert caught == ["'nowhere' is not a state of the conversation conversation"]


@pytest.mark.asyncio
async def test_a_step_that_returns_nothing_stays_where_it_is():
    app = make_app()
    calls = []

    async def entry(update, context):
        calls.append("entry")
        return "name"

    async def keep(update, context):
        calls.append(f"keep:{update.message.text}")

    handler = ConversationHandler(entry_points=[CommandHandler("go", entry)],
                                  states={"name": [MessageHandler(filters.TEXT, keep)]})
    app.add_handler(handler)
    await app.process_update(message("/go"))
    await app.process_update(message("one"))
    await app.process_update(message("two"))
    assert handler.conversations["conversation:5"].state == "name"
    assert calls == ["entry", "keep:one", "keep:two"]


def test_conversation_repr_shows_state_and_data():
    assert repr(Conversation("name", {"a": 1})) == "Conversation(state='name', data={'a': 1})"
