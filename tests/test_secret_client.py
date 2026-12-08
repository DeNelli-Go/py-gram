import asyncio

import pytest

from pygram import Client
from pygram.raw import functions, types
from pygram.secret import Action, Chat, SecretChatEvent, SecretMessage, State

from .fake_server import DH_G, DH_PRIME, FakeServer

P = DH_PRIME.to_bytes(256, "big")
PEER = types.InputPeerUser(user_id=99, access_hash=1)


@pytest.fixture
async def server():
    s = FakeServer()
    await s.start()
    s.handlers[functions.auth.ImportBotAuthorization] = lambda r: types.auth.Authorization(
        user=types.User(id=7, bot=False, first_name="Me"))
    s.handlers[functions.help.GetNearestDc] = lambda r: types.NearestDc(country="IN", this_dc=2, nearest_dc=2)
    s.handlers[functions.messages.GetDhConfig] = lambda r: types.messages.DhConfig(g=DH_G, p=P, version=1, random=b"")
    yield s
    await s.stop()


async def make(server, **kw):
    app = Client("t", 1, "hash", bot_token="1:abc", in_memory=True,
                 server=("127.0.0.1", server.port), keys=[server.key], **kw)
    await app.start()
    app.events = []
    app.add_handler(lambda o: app.events.append(o), lambda o: isinstance(o, (SecretMessage, SecretChatEvent)))
    return app


async def settle(app, n=1):
    for _ in range(100):
        if len(app.events) >= n:
            return
        await asyncio.sleep(0.01)


def enc_chat(cid, gab, fp):
    return types.EncryptedChat(id=cid, access_hash=77, date=1, admin_id=7, participant_id=99,
                               g_a_or_b=gab, key_fingerprint=fp)


def enc_msg(cid, payload, rid):
    return types.UpdateNewEncryptedMessage(
        message=types.EncryptedMessage(random_id=rid, chat_id=cid, date=5, bytes=payload,
                                       file=types.EncryptedFileEmpty()), qts=1)


async def start_ready(server, app):
    got = {}

    def request(r):
        got["ga"] = r.g_a
        return types.EncryptedChatWaiting(id=5, access_hash=77, date=1, admin_id=7, participant_id=99)

    server.handlers[functions.messages.RequestEncryption] = request
    chat = await app.start_secret_chat(PEER)
    assert chat.state == State.WAITING and chat.id == 5
    peer = Chat.new_incoming(5, 77, 7, P, DH_G, got["ga"])
    gb, fp = peer.accept(P, DH_G)
    await app._dispatch(types.UpdateEncryption(chat=enc_chat(5, gb, fp), date=2))
    await settle(app)
    assert app.get_secret_chat(5).state == State.READY
    assert app.events[-1].kind == "ready"
    return peer


async def test_start_confirm_send_and_receive(server):
    app = await make(server)
    peer = await start_ready(server, app)

    sent = {}
    server.handlers[functions.messages.SendEncrypted] = lambda r: sent.update(r=r) or types.messages.SentEncryptedMessage(date=3)
    await app.send_secret_message(5, "hello", ttl=10)
    assert peer.open(sent["r"].data).text == "hello"
    assert sent["r"].peer.chat_id == 5

    payload, rid = peer.seal_text("hi back")
    await app._dispatch(enc_msg(5, payload, rid))
    await settle(app, 2)
    m = app.events[-1]
    assert isinstance(m, SecretMessage) and m.text == "hi back" and m.random_id == rid

    await app._dispatch(enc_msg(5, payload, rid))  # replayed delivery
    await asyncio.sleep(0.05)
    assert len(app.events) == 2
    await app.disconnect()


async def test_gap_asks_for_resend(server):
    app = await make(server)
    peer = await start_ready(server, app)
    got = []
    server.handlers[functions.messages.SendEncryptedService] = lambda r: got.append(r) or types.messages.SentEncryptedMessage(date=3)
    peer.seal_text("lost")
    payload, rid = peer.seal_text("second")
    await app._dispatch(enc_msg(5, payload, rid))
    assert len(got) == 1
    resend = peer.open(got[0].data).service
    assert resend.kind == "resend" and resend.start_seq == 0 and resend.end_seq == 0
    await app.disconnect()


async def test_incoming_request_accept_and_discard(server):
    app = await make(server)
    a, ga = Chat.new_request(P, DH_G, 7)
    req = types.EncryptedChatRequested(id=8, access_hash=3, date=1, admin_id=99, participant_id=7, g_a=ga)
    await app._dispatch(types.UpdateEncryption(chat=req, date=1))
    await settle(app)
    assert app.events[-1].kind == "requested"
    assert app.get_secret_chat(8).state == State.REQUESTED

    acc = {}
    server.handlers[functions.messages.AcceptEncryption] = lambda r: acc.update(r=r) or enc_chat(8, b"", 0)
    await app.accept_secret_chat(8)
    a.confirm(8, 3, P, acc["r"].g_b, acc["r"].key_fingerprint)
    assert app.get_secret_chat(8).fingerprint == a.fingerprint

    await app._dispatch(types.UpdateEncryption(chat=types.EncryptedChatDiscarded(id=8), date=9))
    await settle(app, 2)
    assert app.get_secret_chat(8).state == State.DISCARDED
    assert app.events[-1].kind == "discarded"
    await app.disconnect()


async def test_auto_accept(server):
    app = await make(server)
    app.auto_accept_secret_chats = True
    server.handlers[functions.messages.AcceptEncryption] = lambda r: enc_chat(8, b"", 0)
    _, ga = Chat.new_request(P, DH_G, 7)
    req = types.EncryptedChatRequested(id=8, access_hash=3, date=1, admin_id=99, participant_id=7, g_a=ga)
    await app._dispatch(types.UpdateEncryption(chat=req, date=1))
    await settle(app, 2)
    assert [e.kind for e in app.events] == ["requested", "ready"]
    assert app.get_secret_chat(8).state == State.READY
    await app.disconnect()


async def test_chats_survive_restart(server):
    app = await make(server)
    peer = await start_ready(server, app)
    saved = app.storage.get("secret_chats")
    app2 = await make(server)
    app2.storage.set("secret_chats", saved)
    payload, rid = peer.seal_text("after restart")
    await app2._dispatch(enc_msg(5, payload, rid))
    await settle(app2)
    assert app2.events[-1].text == "after restart"
    await app.disconnect()
    await app2.disconnect()


async def test_bad_dh_request_is_discarded(server):
    app = await make(server)
    discarded = []
    server.handlers[functions.messages.DiscardEncryption] = lambda r: discarded.append(r) or types.BoolTrue()
    req = types.EncryptedChatRequested(id=9, access_hash=3, date=1, admin_id=99, participant_id=7, g_a=(5).to_bytes(256, "big"))
    await app._dispatch(types.UpdateEncryption(chat=req, date=1))
    assert len(discarded) == 1 and not app.get_secret_chats()
    await app.disconnect()


async def test_difference_replays_encrypted_messages(server):
    app = await make(server)
    peer = await start_ready(server, app)
    payload, rid = peer.seal_text("while offline")
    em = types.EncryptedMessage(random_id=rid, chat_id=5, date=5, bytes=payload, file=types.EncryptedFileEmpty())
    st = types.updates.State(pts=1, qts=2, date=6, seq=1, unread_count=0)
    server.handlers[functions.updates.GetDifference] = lambda r: types.updates.Difference(
        new_messages=[], new_encrypted_messages=[em], other_updates=[], chats=[], users=[], state=st)
    await app.recover_updates()
    await settle(app, 2)
    assert app.events[-1].text == "while offline"
    await app.disconnect()
