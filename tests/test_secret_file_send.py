import hashlib

import pytest

from pygram.raw import functions, types
from pygram.secret.files import FileKey, decrypt_bytes
from pygram.secret.wire import Media

from .fake_server import DH_G, DH_PRIME, FakeServer
from .test_secret_client import P, enc_msg, make, settle, start_ready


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


@pytest.fixture
def uploads(server):
    store = {"parts": {}, "sent": None, "order": []}

    def save(r):
        store["parts"][r.file_part] = r.bytes
        store["order"].append(r.file_part)
        return types.BoolTrue()

    def send(r):
        store["sent"] = r
        return types.messages.SentEncryptedMessage(date=3)

    server.handlers[functions.upload.SaveFilePart] = save
    server.handlers[functions.messages.SendEncryptedFile] = send
    return store


def cipher(store):
    return b"".join(store["parts"][i] for i in range(len(store["parts"])))


async def test_send_secret_file_uploads_and_seals(server, uploads):
    app = await make(server)
    peer = await start_ready(server, app)
    body = b"the quick brown fox " * 100
    rid = await app.send_secret_file(5, body, file_name="notes.txt",
                                     mime_type="text/plain", caption="read me")
    sent = uploads["sent"]
    assert sent.random_id == rid
    assert sent.peer.chat_id == 5
    assert sent.file.parts == len(uploads["parts"])
    assert uploads["order"] == list(range(len(uploads["parts"])))
    opened = peer.open(sent.data)
    assert opened.has_media is True
    assert opened.media.kind == "document"
    assert opened.media.file_name == "notes.txt"
    assert opened.media.mime_type == "text/plain"
    assert opened.media.size == len(body)
    assert opened.media.caption == "read me"
    await app.disconnect()


async def test_the_peer_recovers_the_exact_bytes(server, uploads):
    app = await make(server)
    peer = await start_ready(server, app)
    body = bytes(range(256)) * 40
    await app.send_secret_file(5, body, file_name="blob.bin")
    sent = uploads["sent"]
    opened = peer.open(sent.data)
    key = FileKey(opened.media.key, opened.media.iv)
    assert key.fingerprint == (sent.file.key_fingerprint & 0xFFFFFFFF)
    assert decrypt_bytes(cipher(uploads), key, opened.media.size) == body
    await app.disconnect()


async def test_uploaded_parts_are_ciphertext(server, uploads):
    app = await make(server)
    await start_ready(server, app)
    body = b"A" * 4096
    await app.send_secret_file(5, body, file_name="a.txt")
    data = cipher(uploads)
    assert len(data) == len(body)
    assert data != body
    assert b"AAAA" not in data
    await app.disconnect()


async def test_the_checksum_covers_the_ciphertext(server, uploads):
    app = await make(server)
    await start_ready(server, app)
    await app.send_secret_file(5, b"x" * 1000, file_name="x.txt")
    assert uploads["sent"].file.md5_checksum == hashlib.md5(cipher(uploads)).hexdigest()
    await app.disconnect()


async def test_reply_and_ttl_travel_with_the_file(server, uploads):
    app = await make(server)
    peer = await start_ready(server, app)
    await app.send_secret_file(5, b"data", file_name="d.txt", ttl=30, reply_to_message_id=4242)
    opened = peer.open(uploads["sent"].data)
    assert opened.ttl == 30
    assert opened.reply_to_id == 4242
    await app.disconnect()


async def test_each_file_gets_its_own_key(server, uploads):
    app = await make(server)
    peer = await start_ready(server, app)
    await app.send_secret_file(5, b"one", file_name="1.txt")
    first = peer.open(uploads["sent"].data).media
    await app.send_secret_file(5, b"two", file_name="2.txt")
    second = peer.open(uploads["sent"].data).media
    assert (first.key, first.iv) != (second.key, second.iv)
    await app.disconnect()


async def test_a_file_larger_than_one_part(server, uploads):
    app = await make(server)
    peer = await start_ready(server, app)
    body = b"z" * (600 * 1024)
    await app.send_secret_file(5, body, file_name="big.bin")
    sent = uploads["sent"]
    assert sent.file.parts >= 2
    opened = peer.open(sent.data)
    key = FileKey(opened.media.key, opened.media.iv)
    assert decrypt_bytes(cipher(uploads), key, opened.media.size) == body
    await app.disconnect()


async def test_an_incoming_media_message_reaches_the_handler(server, uploads):
    app = await make(server)
    peer = await start_ready(server, app)
    incoming, rid = peer.seal_media(Media(kind="document", key=b"k" * 32, iv=b"i" * 32,
                                          size=7, file_name="p.bin"), "hi")
    await app._dispatch(enc_msg(5, incoming, rid))
    await settle(app, 2)
    event = app.events[-1]
    assert event.has_media is True
    assert event.media.file_name == "p.bin"
    assert event.text == "hi"
    await app.disconnect()
