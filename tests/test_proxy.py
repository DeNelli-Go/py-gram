"""Proxy transport tests: handshake bytes, auth, failures and a full login through a tunnel."""
import asyncio
import base64
import ipaddress
import struct

import pytest

from pygram import Client
from pygram.connection import HttpProxy, Socks5Proxy, Transport, parse_proxy
from pygram.connection.proxy import socks_address
from pygram.errors import ConnectionLost
from pygram.raw import functions, types

from .fake_server import FakeServer
from .test_client import auth_ok


async def pump(reader, writer, upstream_r, upstream_w):
    """Copy bytes both ways until either side closes."""
    async def one(src, dst):
        try:
            while True:
                data = await src.read(65536)
                if not data:
                    break
                dst.write(data)
                await dst.drain()
        except (OSError, ConnectionError):
            pass
        finally:
            try:
                dst.close()
            except Exception:
                pass

    await asyncio.gather(one(reader, upstream_w), one(upstream_r, writer))


class FakeSocks5:
    """A tiny SOCKS5 server that records the handshake and tunnels to the target."""

    def __init__(self, require_auth=False, user="u", password="p", reply=0):
        self.require_auth = require_auth
        self.user = user
        self.password = password
        self.reply = reply
        self.methods = []
        self.target = None
        self.auth_seen = None
        self.port = 0
        self._srv = None

    async def start(self):
        self._srv = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._srv.sockets[0].getsockname()[1]

    async def stop(self):
        self._srv.close()
        await self._srv.wait_closed()

    async def _handle(self, r, w):
        _, n = await r.readexactly(2)
        self.methods = list(await r.readexactly(n))
        if self.require_auth:
            if 2 not in self.methods:
                w.write(b"\x05\xff")
                await w.drain()
                w.close()
                return
            w.write(b"\x05\x02")
            await w.drain()
            _, ulen = await r.readexactly(2)
            user = (await r.readexactly(ulen)).decode()
            plen = (await r.readexactly(1))[0]
            password = (await r.readexactly(plen)).decode()
            self.auth_seen = (user, password)
            ok = user == self.user and password == self.password
            w.write(b"\x01" + (b"\x00" if ok else b"\x01"))
            await w.drain()
            if not ok:
                w.close()
                return
        else:
            w.write(b"\x05\x00")
            await w.drain()

        _, cmd, _, atyp = await r.readexactly(4)
        if atyp == 1:
            host = ".".join(str(b) for b in await r.readexactly(4))
        elif atyp == 3:
            n = (await r.readexactly(1))[0]
            host = (await r.readexactly(n)).decode()
        else:
            host = str(ipaddress.ip_address(await r.readexactly(16)))
        port = struct.unpack(">H", await r.readexactly(2))[0]
        self.target = (host, port)

        if self.reply:
            w.write(bytes([5, self.reply, 0, 1]) + b"\x00" * 4 + b"\x00\x00")
            await w.drain()
            w.close()
            return
        try:
            ur, uw = await asyncio.open_connection(host, port)
        except OSError:
            w.write(bytes([5, 4, 0, 1]) + b"\x00" * 4 + b"\x00\x00")
            await w.drain()
            w.close()
            return
        w.write(bytes([5, 0, 0, 1]) + b"\x7f\x00\x00\x01" + b"\x00\x00")
        await w.drain()
        await pump(r, w, ur, uw)


class FakeHttpProxy:
    """A CONNECT-only HTTP proxy that records the request it was given."""

    def __init__(self, require_auth=False, user="u", password="p"):
        self.require_auth = require_auth
        self.user = user
        self.password = password
        self.request_line = ""
        self.headers = {}
        self.target = None
        self.port = 0
        self._srv = None

    async def start(self):
        self._srv = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._srv.sockets[0].getsockname()[1]

    async def stop(self):
        self._srv.close()
        await self._srv.wait_closed()

    async def _handle(self, r, w):
        self.request_line = (await r.readline()).decode().strip()
        while True:
            line = await r.readline()
            if line in (b"\r\n", b"\n", b""):
                break
            key, _, value = line.decode().partition(":")
            self.headers[key.strip().lower()] = value.strip()

        if self.require_auth:
            want = "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
            if self.headers.get("proxy-authorization") != want:
                w.write(b"HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n\r\n")
                await w.drain()
                w.close()
                return

        parts = self.request_line.split()
        target = parts[1] if len(parts) > 1 else ""
        host, _, port = target.rpartition(":")
        self.target = (host, int(port or 443))
        try:
            ur, uw = await asyncio.open_connection(host, int(port))
        except OSError:
            w.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            await w.drain()
            w.close()
            return
        w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await w.drain()
        await pump(r, w, ur, uw)


@pytest.fixture
async def server():
    s = FakeServer()
    await s.start()
    yield s
    await s.stop()


def bot_client(server, proxy):
    return Client("t", 1, "hash", in_memory=True, server=("127.0.0.1", server.port),
                  keys=[server.key], bot_token="1:abc", proxy=proxy)


def login_handlers(server):
    server.handlers[functions.auth.ImportBotAuthorization] = lambda r: auth_ok(
        types.User(id=7, bot=True, bot_info_version=1, first_name="B"))
    server.handlers[functions.help.GetNearestDc] = lambda r: types.NearestDc(
        country="IN", this_dc=2, nearest_dc=2)


# ---- parsing ----

def test_parse_proxy_forms():
    p = parse_proxy("socks5://alice:secret@127.0.0.1:1080")
    assert isinstance(p, Socks5Proxy)
    assert (p.host, p.port, p.username, p.password) == ("127.0.0.1", 1080, "alice", "secret")

    bare = parse_proxy("127.0.0.1:9050")
    assert isinstance(bare, Socks5Proxy) and bare.port == 9050

    http = parse_proxy("http://proxy.local")
    assert isinstance(http, HttpProxy) and http.port == 8080

    tuple_form = parse_proxy(("127.0.0.1", 1081))
    assert isinstance(tuple_form, Socks5Proxy) and tuple_form.port == 1081

    given = Socks5Proxy("127.0.0.1", 1082)
    assert parse_proxy(given) is given
    assert parse_proxy(None) is None and parse_proxy("") is None


def test_parse_proxy_errors():
    with pytest.raises(ValueError):
        parse_proxy("https://proxy.local:8443")
    with pytest.raises(ValueError):
        parse_proxy("ftp://proxy.local")
    with pytest.raises(ValueError):
        parse_proxy("socks5://")
    with pytest.raises(ValueError):
        parse_proxy(("host",))


def test_socks_address_blocks():
    assert socks_address("1.2.3.4") == b"\x01\x01\x02\x03\x04"
    assert socks_address("::1") == b"\x04" + ipaddress.ip_address("::1").packed
    domain = socks_address("example.com")
    assert domain[:2] == b"\x03\x0b" and domain[2:] == b"example.com"


# ---- SOCKS5 ----

async def test_client_login_through_socks5(server):
    login_handlers(server)
    proxy = FakeSocks5()
    await proxy.start()
    try:
        app = bot_client(server, f"socks5://127.0.0.1:{proxy.port}")
        await app.start()
        assert app.me.id == 7
        assert proxy.target == ("127.0.0.1", server.port)
        assert proxy.methods == [0x00]  # no auth offered when no credentials are set
        await app.stop()
    finally:
        await proxy.stop()


async def test_socks5_username_password(server):
    login_handlers(server)
    proxy = FakeSocks5(require_auth=True, user="alice", password="s3cret")
    await proxy.start()
    try:
        app = bot_client(server, f"socks5://alice:s3cret@127.0.0.1:{proxy.port}")
        await app.start()
        assert app.me.id == 7
        assert proxy.auth_seen == ("alice", "s3cret")
        assert 0x02 in proxy.methods
        await app.stop()
    finally:
        await proxy.stop()


async def test_socks5_wrong_password(server):
    proxy = FakeSocks5(require_auth=True, user="alice", password="right")
    await proxy.start()
    try:
        app = bot_client(server, f"socks5://alice:wrong@127.0.0.1:{proxy.port}")
        with pytest.raises(ConnectionLost):
            await app.connect()
    finally:
        await proxy.stop()


async def test_socks5_refused_target(server):
    proxy = FakeSocks5(reply=5)  # connection refused
    await proxy.start()
    try:
        with pytest.raises(ConnectionLost) as err:
            await Transport.connect("127.0.0.1", server.port, proxy=Socks5Proxy("127.0.0.1", proxy.port))
        assert "refused" in str(err.value)
    finally:
        await proxy.stop()


async def test_socks5_proxy_down():
    with pytest.raises(ConnectionLost):
        await Transport.connect("127.0.0.1", 443, proxy=Socks5Proxy("127.0.0.1", 1))


# ---- HTTP CONNECT ----

async def test_client_login_through_http_proxy(server):
    login_handlers(server)
    proxy = FakeHttpProxy()
    await proxy.start()
    try:
        app = bot_client(server, f"http://127.0.0.1:{proxy.port}")
        await app.start()
        assert app.me.id == 7
        assert proxy.target == ("127.0.0.1", server.port)
        assert proxy.request_line.startswith("CONNECT 127.0.0.1:")
        assert proxy.headers.get("host") == f"127.0.0.1:{server.port}"
        await app.stop()
    finally:
        await proxy.stop()


async def test_http_proxy_basic_auth(server):
    login_handlers(server)
    proxy = FakeHttpProxy(require_auth=True, user="alice", password="s3cret")
    await proxy.start()
    try:
        app = bot_client(server, f"http://alice:s3cret@127.0.0.1:{proxy.port}")
        await app.start()
        assert app.me.id == 7
        await app.stop()
    finally:
        await proxy.stop()


async def test_http_proxy_rejects_bad_auth(server):
    proxy = FakeHttpProxy(require_auth=True, user="alice", password="right")
    await proxy.start()
    try:
        with pytest.raises(ConnectionLost) as err:
            await Transport.connect("127.0.0.1", server.port, proxy=HttpProxy("127.0.0.1", proxy.port))
        assert "407" in str(err.value)
    finally:
        await proxy.stop()


# ---- direct connections are unaffected ----

async def test_direct_connection_still_works(server):
    login_handlers(server)
    app = Client("t", 1, "hash", in_memory=True, server=("127.0.0.1", server.port),
                 keys=[server.key], bot_token="1:abc")
    assert app.proxy is None
    await app.start()
    assert app.me.id == 7
    await app.stop()
