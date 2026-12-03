"""Media upload and download against the fake server."""
import os

import pytest

from pygram import media as media_mod
from pygram.raw import functions, types
from pygram.types import Audio, Message, Photo, Video, Voice

from .fake_server import FakeServer
from .test_client import make
from .test_methods import PEER, USER, logged_in, msg


@pytest.fixture
async def server():
    s = FakeServer()
    await s.start()
    yield s
    await s.stop()


def photo_result(mid=1, text=""):
    photo = types.Photo(id=123, access_hash=11, file_reference=b"ref", date=1,
                        sizes=[types.PhotoSize(type="y", w=800, h=600, size=5000),
                               types.PhotoSize(type="m", w=320, h=240, size=1200)], dc_id=2)
    m = msg(mid=mid, text=text, media=types.MessageMediaPhoto(photo=photo, ttl_seconds=None))
    return types.Updates(updates=[types.UpdateNewMessage(message=m, pts=1, pts_count=1)],
                         users=[USER], chats=[], date=1, seq=1)


async def test_upload_small_file_parts(server):
    app = await logged_in(server)
    parts = []
    server.handlers[functions.upload.SaveFilePart] = lambda r: parts.append((r.file_part, r.bytes)) or types.BoolTrue()
    server.handlers[functions.messages.SendMedia] = lambda r: photo_result()
    data = os.urandom(media_mod.PART + 100)  # two parts
    m = await app.send_photo(PEER, data, caption="pic")
    assert [p for p, _ in parts] == [0, 1] and b"".join(b for _, b in parts) == data
    assert isinstance(m.photo, Photo) and m.photo.width == 800 and m.photo.thumb == "y"
    await app.disconnect()


async def test_big_file_uses_big_parts(server, monkeypatch):
    monkeypatch.setattr(media_mod, "BIG_FILE_MIN", 100)
    app = await logged_in(server)
    calls = []
    server.handlers[functions.upload.SaveBigFilePart] = lambda r: calls.append(r) or types.BoolTrue()
    server.handlers[functions.messages.SendMedia] = lambda r: photo_result()
    m = await app.send_photo(PEER, os.urandom(250))
    assert all(c.file_total_parts == 1 for c in calls) and isinstance(m, Message)
    await app.disconnect()


async def test_send_video_and_voice_and_audio(server):
    app = await logged_in(server)
    seen = []
    doc_result = lambda r: (seen.append(r.media), types.Updates(
        updates=[types.UpdateNewMessage(message=msg(text="c", media=types.MessageMediaDocument(
            document=types.Document(id=9, access_hash=2, file_reference=b"r2", date=1, mime_type=r.media.mime_type,
                                    size=10, thumbs=[], attributes=r.media.attributes, dc_id=2),
            ttl_seconds=None)), pts=1, pts_count=1)], users=[USER], chats=[], date=1, seq=1))[1]
    server.handlers[functions.upload.SaveFilePart] = lambda r: types.BoolTrue()
    server.handlers[functions.messages.SendMedia] = doc_result
    mv = await app.send_video(PEER, b"v", duration=7, width=640, height=360, file_name="v.mp4")
    assert isinstance(mv.video, Video) and mv.video.duration == 7
    ma = await app.send_audio(PEER, b"a", duration=3, performer="p", title="t", file_name="a.mp3")
    assert isinstance(ma.audio, Audio) and ma.audio.performer == "p"
    mo = await app.send_voice(PEER, b"o", duration=2)
    assert isinstance(mo.voice, Voice) and mo.voice.duration == 2
    assert all(isinstance(x, types.InputMediaUploadedDocument) for x in seen)
    await app.disconnect()


async def test_download_photo_and_document(server, tmp_path):
    app = await logged_in(server)
    payload = os.urandom(media_mod.PART + 7)
    def get_file(r):
        chunk = payload[r.offset:r.offset + r.limit]
        return types.upload.File(type=types.storage.FileJpeg(), mtime=1, bytes=chunk)
    server.handlers[functions.upload.GetFile] = get_file
    server.handlers[functions.messages.SendMedia] = lambda r: photo_result()
    server.handlers[functions.upload.SaveFilePart] = lambda r: types.BoolTrue()
    m = await app.send_photo(PEER, b"img")
    assert m.photo.access_hash == 11 and m.photo.file_reference == b"ref"
    out = tmp_path / "p.bin"
    data = await app.download_media(m, str(out))
    assert data == payload and out.read_bytes() == payload
    # document location branch
    m.document = m.photo = None
    from pygram.types import Document
    m.document = Document(file_id="55", access_hash=1, file_reference=b"x", file_name="d")
    data2 = await app.download_media(m)
    assert data2 == payload
    await app.disconnect()
