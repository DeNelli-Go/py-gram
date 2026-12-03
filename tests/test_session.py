import asyncio

import pytest

from pygram.connection import Transport
from pygram.errors import ConnectionLost, FloodWait
from pygram.raw import functions, types
from pygram.session import MsgIds, Session, authorize, generate_auth_key

from .fake_server import FakeServer


@pytest.fixture
async def server():
    s = FakeServer()
    await s.start()
    yield s
    await s.stop()


async def open_session(server, on_update=None):
    t, ids, res = await authorize("127.0.0.1", server.port, 2, keys=[server.key])
    assert res.key == server.auth_key and res.salt == server.salt
    s = Session(t, res.key, res.salt, ids, on_update)
    s.start()
    return s


async def test_key_exchange_agrees_on_key_and_salt(server):
    t = await Transport.connect("127.0.0.1", server.port)
    res = await generate_auth_key(t, MsgIds(), 2, keys=[server.key], legacy=False)
    assert len(res.key) == 256 and res.key == server.auth_key and res.salt == server.salt
    await t.close()


async def test_key_exchange_legacy_padding(server):
    server.legacy_padding = True
    t = await Transport.connect("127.0.0.1", server.port)
    res = await generate_auth_key(t, MsgIds(), 2, keys=[server.key], legacy=True)
    assert res.key == server.auth_key
    await t.close()


async def test_authorize_falls_back_to_the_other_padding(server):
    server.legacy_padding = True  # the server refuses RSA_PAD, authorize must retry
    t, ids, res = await authorize("127.0.0.1", server.port, 2, keys=[server.key])
    assert res.key == server.auth_key
    await t.close()


async def test_unknown_server_key_is_refused(server):
    from pygram.crypto import load_server_keys
    from pygram.errors import AuthKeyError

    t = await Transport.connect("127.0.0.1", server.port)
    with pytest.raises(AuthKeyError):
        await generate_auth_key(t, MsgIds(), 2, keys=load_server_keys())
    await t.close()


async def test_ping_and_rpc_result(server):
    s = await open_session(server)
    assert await s.ping() >= 0
    r = await s.invoke(functions.help.GetNearestDc())
    assert isinstance(r, types.NearestDc) and (r.country, r.nearest_dc) == ("IN", 4)
    await s.close()


async def test_rpc_error_becomes_flood_wait(server):
    s = await open_session(server)
    with pytest.raises(FloodWait) as e:
        await s.invoke(functions.account.GetPassword())
    assert e.value.code == 420 and e.value.seconds == 3
    await s.close()


async def test_gzip_packed_vector_of_longs(server):
    s = await open_session(server)
    assert await s.invoke(functions.messages.ReceivedQueue(max_qts=1)) == [7, -8, 9]
    await s.close()


async def test_bad_server_salt_is_adopted_and_request_resent(server):
    s = await open_session(server)
    server.bad_salt_once = True
    r = await s.invoke(functions.help.GetNearestDc())
    assert isinstance(r, types.NearestDc) and s.salt == 0x1234
    await s.close()


async def test_container_delivers_result_and_update(server):
    got = []

    async def on_update(u):
        got.append(u)

    s = await open_session(server, on_update)
    server.updates_with_next = True
    r = await s.invoke(functions.help.GetNearestDc())
    assert isinstance(r, types.NearestDc)
    for _ in range(50):
        if got:
            break
        await asyncio.sleep(0.02)
    assert any(isinstance(u, types.UpdatesTooLong) for u in got)
    await s.close()


async def test_content_messages_are_acknowledged(server):
    s = await open_session(server)
    await s.invoke(functions.help.GetNearestDc())
    for _ in range(50):
        if server.acked:
            break
        await asyncio.sleep(0.02)
    assert server.acked
    await s.close()


async def test_closed_session_fails_pending_and_new_requests(server):
    s = await open_session(server)
    await s.close()
    with pytest.raises(ConnectionLost):
        await s.invoke(functions.help.GetNearestDc())


async def test_damaged_frames_are_ignored(server):
    s = await open_session(server)
    frame = s.encrypt(s.ids.next(), 1, b"x" * 8)
    with pytest.raises(ValueError):
        s.decrypt(frame)  # client-direction frame does not verify as a server frame
    with pytest.raises(ValueError):
        s.decrypt(b"\x00" * 40)
    await s.close()
