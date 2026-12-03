import os

import pytest

from pygram import Client
from pygram.errors import FloodWait, RPCError
from pygram.raw import functions, types
from pygram.storage import FileStorage

from .fake_server import DH_G, DH_PRIME, FakeServer
from .test_srp import Algo

USER = types.User(id=42, first_name="Test", bot=False, access_hash=5)


def auth_ok(user=USER):
    return types.auth.Authorization(user=user)


@pytest.fixture
async def server():
    s = FakeServer()
    await s.start()
    yield s
    await s.stop()


def make(server, **kw):
    return Client("t", 1, "hash", in_memory=True, server=("127.0.0.1", server.port), keys=[server.key], **kw)


async def test_bot_login_sends_init_connection_once(server):
    server.handlers[functions.auth.ImportBotAuthorization] = lambda r: auth_ok(types.User(id=7, bot=True, bot_info_version=1, first_name="B"))
    server.handlers[functions.help.GetNearestDc] = lambda r: types.NearestDc(country="IN", this_dc=2, nearest_dc=2)
    app = make(server, bot_token="1:abc")
    await app.start()
    assert app.me.id == 7 and app.storage.get("is_bot") is True
    await app.invoke(functions.help.GetNearestDc())
    assert server.inits == 1  # the wrapper goes out with the first request only
    await app.stop()


async def test_phone_login_with_code_and_two_step_password(server):
    p = DH_PRIME
    algo = Algo(salt1=os.urandom(40), salt2=os.urandom(16), g=DH_G, p=p.to_bytes(256, "big"))
    srv = {}

    def get_password(r):
        from pygram.crypto.srp import _h, _pad, password_hash
        x = int.from_bytes(password_hash("pw", algo.salt1, algo.salt2), "big")
        v = pow(DH_G, x, p)
        k = int.from_bytes(_h(_pad(p), _pad(DH_G)), "big")
        srv["b"] = int.from_bytes(os.urandom(256), "big")
        srv["v"] = v
        srv["B"] = (k * v + pow(DH_G, srv["b"], p)) % p
        return types.account.Password(has_password=True, current_algo=algo, new_algo=types.PasswordKdfAlgoUnknown(), new_secure_algo=types.SecurePasswordKdfAlgoUnknown(), secure_random=b"", srp_B=srv["B"].to_bytes(256, "big"), srp_id=5)

    def check(r):
        from pygram.crypto.srp import _h, _pad
        A = int.from_bytes(r.password.A, "big")
        u = int.from_bytes(_h(_pad(A), _pad(srv["B"])), "big")
        s = pow(A * pow(srv["v"], u, p) % p, srv["b"], p)
        key = _h(_pad(s))
        xor = bytes(i ^ j for i, j in zip(_h(_pad(p)), _h(_pad(DH_G))))
        want = _h(xor, _h(algo.salt1), _h(algo.salt2), _pad(A), _pad(srv["B"]), key)
        return auth_ok() if r.password.M1 == want else (400, "PASSWORD_HASH_INVALID")

    server.handlers[functions.auth.SendCode] = lambda r: types.auth.SentCode(
        type=types.auth.SentCodeTypeApp(length=5), phone_code_hash="H", timeout=None)
    server.handlers[functions.auth.SignIn] = lambda r: (401, "SESSION_PASSWORD_NEEDED") if r.phone_code == "12345" else (400, "PHONE_CODE_INVALID")
    server.handlers[functions.account.GetPassword] = get_password
    server.handlers[functions.auth.CheckPassword] = check
    app = make(server, phone_number="+911234567890")
    await app.start(code_callback=lambda: "12345", password_callback=lambda: "pw")
    assert app.me.id == 42 and app.storage.get("user_id") == 42
    await app.stop()

    bad = make(server, phone_number="+911234567890")
    with pytest.raises(RPCError) as e:
        await bad.start(code_callback=lambda: "12345", password_callback=lambda: "nope")
    assert e.value.message == "PASSWORD_HASH_INVALID"
    await bad.disconnect()


async def test_short_flood_wait_is_slept_and_retried(server):
    calls = []

    def h(r):
        calls.append(1)
        return (420, "FLOOD_WAIT_1") if len(calls) == 1 else types.NearestDc(country="IN", this_dc=2, nearest_dc=2)

    server.handlers[functions.help.GetNearestDc] = h
    app = make(server)
    await app.connect()
    r = await app.invoke(functions.help.GetNearestDc())
    assert r.country == "IN" and len(calls) == 2
    await app.disconnect()


async def test_long_flood_wait_is_raised(server):
    server.handlers[functions.help.GetNearestDc] = lambda r: (420, "FLOOD_WAIT_999")
    app = make(server, sleep_threshold=5)
    await app.connect()
    with pytest.raises(FloodWait) as e:
        await app.invoke(functions.help.GetNearestDc())
    assert e.value.seconds == 999
    await app.disconnect()


async def test_phone_migrate_moves_to_the_other_dc():
    a, b = FakeServer(), FakeServer()
    await a.start()
    await b.start()
    addr = {2: ("127.0.0.1", a.port), 4: ("127.0.0.1", b.port)}
    a.handlers[functions.auth.SendCode] = lambda r: (303, "PHONE_MIGRATE_4")
    b.handlers[functions.auth.SendCode] = lambda r: types.auth.SentCode(
        type=types.auth.SentCodeTypeSms(length=5), phone_code_hash="X", timeout=None)
    app = Client("t", 1, "h", in_memory=True, keys=[a.key, b.key])
    app._address = lambda dc: addr[dc]
    await app.connect(2)
    r = await app.send_code("+1555")
    assert r.phone_code_hash == "X" and app.dc_id == 4 and app.storage.get("dc_id") == 4
    await app.disconnect()
    await a.stop()
    await b.stop()


async def test_session_file_keeps_the_auth_key_between_runs(server, tmp_path):
    server.handlers[functions.auth.ImportBotAuthorization] = lambda r: auth_ok(types.User(id=7, bot=True, bot_info_version=1, first_name="B"))
    app = Client("acct", 1, "h", workdir=str(tmp_path), bot_token="1:a", server=("127.0.0.1", server.port), keys=[server.key])
    await app.start()
    key = app.storage.get("auth_key")
    await app.stop()
    st = FileStorage("acct", str(tmp_path))
    assert st.get("auth_key") == key and st.get("user_id") == 7 and st.get("is_bot") is True
    assert st.get("dc_id") == 2
    st.close()


async def test_updates_reach_handlers(server):
    import asyncio
    got = []
    app = make(server)
    app.add_handler(lambda u: got.append(u), lambda u: isinstance(u, types.UpdatesTooLong))
    await app.connect()
    server.updates_with_next = True
    server.handlers[functions.help.GetNearestDc] = lambda r: types.NearestDc(country="IN", this_dc=2, nearest_dc=2)
    await app.invoke(functions.help.GetNearestDc())
    for _ in range(50):
        if got:
            break
        await asyncio.sleep(0.02)
    assert got
    await app.disconnect()
