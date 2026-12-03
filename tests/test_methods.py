"""High-level method wrappers over the raw TL calls, against the fake server."""
import struct

import pytest

from pygram.raw import functions, types
from pygram.raw.tl import VECTOR_ID
from pygram.types import Chat, Message, User

from .fake_server import FakeServer
from .test_client import auth_ok, make, USER

PEER = types.InputPeerUser(user_id=42, access_hash=5)


@pytest.fixture
async def server():
    s = FakeServer()
    await s.start()
    yield s
    await s.stop()


async def logged_in(server):
    server.handlers[functions.auth.ImportBotAuthorization] = lambda r: auth_ok(
        types.User(id=7, first_name="B", bot=True, bot_info_version=1, access_hash=3))
    app = make(server, bot_token="t")
    await app.start()
    return app


def msg(mid=1, text="hi", peer=None, from_id=None, media=None):
    return types.Message(id=mid, peer_id=peer or types.PeerUser(user_id=42),
                         from_id=from_id or types.PeerUser(user_id=42), message=text,
                         media=media, entities=[], reply_markup=None, reply_to=None,
                         date=1700000000, edit_date=None, via_bot_id=None)


async def test_get_me_returns_user_type(server):
    app = await logged_in(server)
    server.handlers[functions.users.GetUsers] = lambda r: struct.pack("<Ii", VECTOR_ID, 1) + USER.write()
    me = await app.get_me()
    assert isinstance(me, User) and me.id == 42 and me.first_name == "Test"
    await app.disconnect()


async def test_send_message_parses_updates(server):
    app = await logged_in(server)
    sent = msg(mid=9, text="hello")
    server.handlers[functions.messages.SendMessage] = lambda r: types.Updates(
        updates=[types.UpdateNewMessage(message=sent, pts=1, pts_count=1)], users=[USER], chats=[], date=1, seq=1)
    m = await app.send_message(PEER, "hello")
    assert isinstance(m, Message) and m.id == 9 and m.text == "hello"
    assert m.chat.type == "private" and m.from_user.id == 42
    await app.disconnect()


async def test_send_message_with_reply_markup_and_no_preview(server):
    app = await logged_in(server)
    seen = {}
    def h(r):
        seen["rm"] = r.reply_markup
        seen["nw"] = r.no_webpage
        return types.Updates(updates=[types.UpdateNewMessage(message=msg(), pts=1, pts_count=1)],
                             users=[USER], chats=[], date=1, seq=1)
    server.handlers[functions.messages.SendMessage] = h
    from pygram.types import InlineKeyboardButton, InlineKeyboardMarkup
    kb = InlineKeyboardMarkup([[InlineKeyboardButton(text="go", url="https://x")]])
    await app.send_message(PEER, "hi", reply_markup=kb, disable_web_page_preview=True)
    assert isinstance(seen["rm"], types.ReplyInlineMarkup) and seen["nw"] is True
    await app.disconnect()


async def test_get_history_folds_messages(server):
    app = await logged_in(server)
    server.handlers[functions.messages.GetHistory] = lambda r: types.messages.Messages(
        messages=[msg(1, "a"), msg(2, "b")], topics=[], chats=[], users=[USER])
    hist = await app.get_history(PEER, limit=2)
    assert [m.text for m in hist] == ["a", "b"]
    await app.disconnect()


async def test_edit_and_delete_and_forward(server):
    app = await logged_in(server)
    edited = msg(mid=3, text="new")
    server.handlers[functions.messages.EditMessage] = lambda r: types.Updates(
        updates=[types.UpdateEditMessage(message=edited, pts=1, pts_count=1)], users=[USER], chats=[], date=1, seq=1)
    m = await app.edit_message_text(PEER, 3, "new")
    assert m.text == "new"
    server.handlers[functions.messages.DeleteMessages] = lambda r: types.messages.AffectedMessages(pts=5, pts_count=2)
    assert await app.delete_messages(PEER, [1, 2]) == 2
    server.handlers[functions.messages.ForwardMessages] = lambda r: types.Updates(
        updates=[types.UpdateNewMessage(message=msg(4, "fwd"), pts=1, pts_count=1)], users=[USER], chats=[], date=1, seq=1)
    out = await app.forward_messages(PEER, PEER, 1)
    assert out[0].text == "fwd"
    await app.disconnect()


async def test_get_chat_and_callback_answer(server):
    app = await logged_in(server)
    server.handlers[functions.users.GetUsers] = lambda r: struct.pack("<Ii", VECTOR_ID, 1) + USER.write()
    c = await app.get_chat(PEER)
    assert isinstance(c, Chat) and c.type == "private" and c.username is None
    server.handlers[functions.messages.SetBotCallbackAnswer] = lambda r: types.BoolTrue()
    assert await app.answer_callback_query(7, text="ok") is True
    await app.disconnect()
