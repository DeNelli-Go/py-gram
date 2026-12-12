import asyncio
import datetime
import ssl

import pytest

from pygram.connection.proxy import HttpsProxy, parse_proxy
from pygram.errors import ConnectionLost


def make_cert(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / "cert.pem"
    key_path = tmp_path / "key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption()))
    return str(cert_path), str(key_path)


class EchoServer:
    def __init__(self):
        self.port = None
        self.server = None

    async def start(self):
        async def handle(reader, writer):
            while True:
                data = await reader.read(1024)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
            writer.close()

        self.server = await asyncio.start_server(handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()


class TlsProxy:
    def __init__(self, cert, key, echo_port, refuse=False):
        self.cert, self.key, self.echo_port = cert, key, echo_port
        self.refuse = refuse
        self.requests = []
        self.port = None

    async def start(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.cert, self.key)

        async def handle(reader, writer):
            line = await reader.readline()
            headers = {}
            while True:
                h = await reader.readline()
                if h in (b"\r\n", b"\n", b""):
                    break
                k, _, v = h.decode().partition(":")
                headers[k.strip().lower()] = v.strip()
            self.requests.append((line.decode().strip(), headers))
            if self.refuse:
                writer.write(b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n")
                await writer.drain()
                writer.close()
                return
            writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            await writer.drain()
            up_r, up_w = await asyncio.open_connection("127.0.0.1", self.echo_port)

            async def pipe(src, dst):
                try:
                    while True:
                        data = await src.read(1024)
                        if not data:
                            break
                        dst.write(data)
                        await dst.drain()
                finally:
                    dst.close()

            await asyncio.gather(pipe(reader, up_w), pipe(up_r, writer))

        self.server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=context)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()


@pytest.fixture
async def echo():
    server = await EchoServer().start()
    yield server
    await server.stop()


def client_context():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def test_parse_proxy_accepts_https():
    p = parse_proxy("https://user:pass@proxy.example:8443")
    assert isinstance(p, HttpsProxy)
    assert p.host == "proxy.example"
    assert p.port == 8443
    assert p.username == "user"
    assert p.password == "pass"


def test_https_defaults_to_port_443():
    p = parse_proxy("https://proxy.example")
    assert p.port == 443


def test_bare_address_is_still_socks5():
    assert type(parse_proxy("127.0.0.1:1080")).__name__ == "Socks5Proxy"


async def test_https_proxy_tunnels_bytes(tmp_path, echo):
    cert, key = make_cert(tmp_path)
    proxy = await TlsProxy(cert, key, echo.port).start()
    try:
        p = HttpsProxy("127.0.0.1", proxy.port, ssl_context=client_context())
        reader, writer = await p.open("127.0.0.1", echo.port)
        writer.write(b"ping through tls")
        await writer.drain()
        assert await asyncio.wait_for(reader.read(64), 5) == b"ping through tls"
        writer.close()
    finally:
        await proxy.stop()


async def test_https_proxy_sends_the_target_and_auth(tmp_path, echo):
    cert, key = make_cert(tmp_path)
    proxy = await TlsProxy(cert, key, echo.port).start()
    try:
        p = HttpsProxy("127.0.0.1", proxy.port, "me", "secret", ssl_context=client_context())
        reader, writer = await p.open("example.com", 443)
        writer.close()
        line, headers = proxy.requests[-1]
        assert line == "CONNECT example.com:443 HTTP/1.1"
        assert headers["proxy-authorization"].startswith("Basic ")
    finally:
        await proxy.stop()


async def test_https_proxy_reports_a_refused_tunnel(tmp_path, echo):
    cert, key = make_cert(tmp_path)
    proxy = await TlsProxy(cert, key, echo.port, refuse=True).start()
    try:
        p = HttpsProxy("127.0.0.1", proxy.port, ssl_context=client_context())
        with pytest.raises(ConnectionLost):
            await p.open("example.com", 443)
    finally:
        await proxy.stop()


async def test_https_proxy_reports_a_dead_proxy():
    p = HttpsProxy("127.0.0.1", 1, ssl_context=client_context())
    with pytest.raises(ConnectionLost):
        await p.open("example.com", 443)
