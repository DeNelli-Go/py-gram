"""CDN download tests: CTR positioning, chunked reads, and token reupload."""
import os

import pytest
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from pygram.cdn import CdnDownloader, ctr_decrypt
from pygram.errors import PygramError
from pygram.raw import functions, types as raw

KEY = bytes(range(32))
IV = bytes(range(16))


def encrypt(data: bytes, offset: int = 0) -> bytes:
    """The CDN side of the encryption, used to build test payloads."""
    block, skip = divmod(offset, 16)
    counter = (int.from_bytes(IV, "big") + block) % (1 << 128)
    enc = Cipher(algorithms.AES(KEY), modes.CTR(counter.to_bytes(16, "big"))).encryptor()
    stream = enc.update(b"\x00" * (skip + len(data)))
    return bytes(a ^ b for a, b in zip(data, stream[skip:]))


def test_ctr_decrypt_roundtrip():
    plain = os.urandom(1000)
    assert ctr_decrypt(encrypt(plain), KEY, IV, 0) == plain


def test_ctr_decrypt_uses_the_file_offset():
    plain = os.urandom(256)
    encrypted = encrypt(plain, offset=4096)
    assert ctr_decrypt(encrypted, KEY, IV, 4096) == plain
    # the same bytes read as if they were at offset 0 must not come out right
    assert ctr_decrypt(encrypted, KEY, IV, 0) != plain


def test_ctr_decrypt_unaligned_offset():
    plain = os.urandom(64)
    encrypted = encrypt(plain, offset=17)
    assert ctr_decrypt(encrypted, KEY, IV, 17) == plain


def test_ctr_decrypt_rejects_bad_key_and_iv():
    with pytest.raises(ValueError):
        ctr_decrypt(b"x" * 16, b"short", IV, 0)
    with pytest.raises(ValueError):
        ctr_decrypt(b"x" * 16, KEY, b"short", 0)
    with pytest.raises(ValueError):
        ctr_decrypt(b"x" * 16, KEY, IV, -1)


class FakeCdn:
    """Serves an encrypted payload the way upload.getCdnFile would."""

    def __init__(self, payload: bytes, chunk: int = 0, reupload_first=False, bad_reply=False):
        self.payload = payload
        self.chunk = chunk  # unused, the downloader's limit drives the chunk size
        self.reupload_first = reupload_first
        self.bad_reply = bad_reply
        self.calls = []
        self.reuploads = []

    async def __call__(self, request):
        self.calls.append(request)
        if isinstance(request, functions.upload.ReuploadCdnFile):
            self.reuploads.append(request.request_token)
            return []
        if isinstance(request, functions.upload.GetCdnFile):
            if self.reupload_first:
                self.reupload_first = False
                return raw.upload.CdnFileReuploadNeeded(request_token=b"req-token")
            if self.bad_reply:
                return raw.upload.File(bytes=b"nope")
            piece = self.payload[request.offset:request.offset + request.limit]
            return raw.upload.CdnFile(bytes=encrypt(piece, request.offset))
        raise AssertionError(f"unexpected request {request}")


def redirect(dc_id=2030, token=b"tok"):
    return raw.upload.FileCdnRedirect(
        dc_id=dc_id, file_token=token, encryption_key=KEY, encryption_iv=IV, file_hashes=[])


async def test_download_reads_every_chunk():
    payload = os.urandom(5000)
    cdn = FakeCdn(payload)
    out = await CdnDownloader(cdn, redirect(), limit=2048).read()
    assert out == payload
    assert len(cdn.calls) == 3  # 2048 + 2048 + 904
    assert [c.offset for c in cdn.calls] == [0, 2048, 4096]
    assert all(c.file_token == b"tok" for c in cdn.calls)


async def test_download_writes_to_a_file(tmp_path):
    payload = os.urandom(3000)
    cdn = FakeCdn(payload)
    target = tmp_path / "file.bin"
    out = await CdnDownloader(cdn, redirect(), limit=1024).read(out=str(target))
    assert out == payload and target.read_bytes() == payload


async def test_download_handles_reupload_needed():
    payload = os.urandom(3000)
    cdn = FakeCdn(payload, reupload_first=True)
    downloader = CdnDownloader(cdn, redirect(), limit=1024)
    out = await downloader.read()
    assert out == payload
    assert downloader.reuploads == 1
    assert cdn.reuploads == [b"req-token"]


async def test_download_rejects_unexpected_answer():
    cdn = FakeCdn(b"x", bad_reply=True)
    with pytest.raises(PygramError):
        await CdnDownloader(cdn, redirect()).read()


async def test_download_empty_file():
    cdn = FakeCdn(b"")
    assert await CdnDownloader(cdn, redirect()).read() == b""


# ---- the client side: follow a redirect to a real (fake) CDN data center ----

from .fake_server import FakeServer  # noqa: E402
from .test_client import auth_ok  # noqa: E402
from pygram import Client  # noqa: E402
from pygram.errors import PygramError  # noqa: E402
from pygram.raw import types as _types  # noqa: E402


async def test_client_follows_cdn_redirect():
    payload = os.urandom(4096)
    cdn = FakeServer()
    await cdn.start()
    main = FakeServer()
    await main.start()
    try:
        def get_file(request):
            return raw.upload.FileCdnRedirect(
                dc_id=2030, file_token=b"tok", encryption_key=KEY, encryption_iv=IV, file_hashes=[])

        def get_cdn_file(request):
            piece = payload[request.offset:request.offset + request.limit]
            return raw.upload.CdnFile(bytes=encrypt(piece, request.offset))

        main.handlers[functions.auth.ImportBotAuthorization] = lambda r: auth_ok(
            _types.User(id=7, bot=True, bot_info_version=1, first_name="B"))
        main.handlers[functions.help.GetNearestDc] = lambda r: _types.NearestDc(
            country="IN", this_dc=2, nearest_dc=2)
        main.handlers[functions.upload.GetFile] = get_file
        cdn.handlers[functions.upload.GetCdnFile] = get_cdn_file

        app = Client("t", 1, "hash", in_memory=True, server=("127.0.0.1", main.port),
                     keys=[main.key, cdn.key], bot_token="1:abc",
                     cdn_dcs={2030: ("127.0.0.1", cdn.port)})
        await app.start()
        location = _types.InputDocumentFileLocation(id=1, access_hash=1, file_reference=b"", thumb_size="")
        data = await app.download_cdn_file(
            raw.upload.FileCdnRedirect(dc_id=2030, file_token=b"tok", encryption_key=KEY,
                                       encryption_iv=IV, file_hashes=[]))
        assert data == payload
        assert location is not None
        await app.stop()
    finally:
        await main.stop()
        await cdn.stop()


async def test_client_without_cdn_address_says_so():
    app = Client("t", 1, "hash", in_memory=True)
    with pytest.raises(PygramError) as err:
        await app.download_cdn_file(raw.upload.FileCdnRedirect(
            dc_id=2030, file_token=b"tok", encryption_key=KEY, encryption_iv=IV, file_hashes=[]))
    assert "2030" in str(err.value)
