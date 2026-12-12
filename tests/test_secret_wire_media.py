import os

import pytest

from pygram.secret.files import new_file_key
from pygram.secret.wire import (
    BadMessageError,
    Media,
    UnsupportedError,
    media_message,
    parse,
    text_message,
)


def document(**kw):
    key = new_file_key()
    base = dict(kind="document", key=key.key, iv=key.iv, size=1024,
                mime_type="application/pdf", file_name="lease.pdf")
    base.update(kw)
    return Media(**base)


def photo(**kw):
    key = new_file_key()
    base = dict(kind="photo", key=key.key, iv=key.iv, size=2048, w=1280, h=720)
    base.update(kw)
    return Media(**base)


def test_document_round_trip():
    m = document(caption="signed copy")
    d = parse(media_message(1, 2, 99, "here it is", m))
    assert d.text == "here it is"
    assert d.has_media is True
    assert d.media.kind == "document"
    assert d.media.file_name == "lease.pdf"
    assert d.media.mime_type == "application/pdf"
    assert d.media.size == 1024
    assert d.media.caption == "signed copy"
    assert d.media.key == m.key
    assert d.media.iv == m.iv


def test_document_fingerprint_survives_the_wire():
    m = document()
    d = parse(media_message(1, 2, 1, "", m))
    assert d.media.fingerprint == m.fingerprint


def test_photo_round_trip():
    m = photo(caption="holiday")
    d = parse(media_message(5, 6, 3, "", m))
    assert d.media.kind == "photo"
    assert d.media.w == 1280
    assert d.media.h == 720
    assert d.media.size == 2048
    assert d.media.caption == "holiday"


def test_photo_thumbnail_round_trip():
    m = photo(thumb=b"\x01\x02\x03\x04", thumb_w=90, thumb_h=60)
    d = parse(media_message(1, 2, 4, "", m))
    assert d.media.thumb == b"\x01\x02\x03\x04"
    assert d.media.thumb_w == 90
    assert d.media.thumb_h == 60


def test_large_document_size_is_64_bit():
    m = document(size=5 * 1024 * 1024 * 1024)
    d = parse(media_message(1, 2, 5, "", m))
    assert d.media.size == 5 * 1024 * 1024 * 1024


def test_empty_media():
    m = Media(kind="empty", key=b"", iv=b"", size=0)
    d = parse(media_message(1, 2, 6, "plain", m))
    assert d.has_media is True
    assert d.media.kind == "empty"


def test_media_with_silent_flag():
    m = document()
    d = parse(media_message(1, 2, 7, "", m, silent=True))
    assert d.silent is True
    assert d.media.kind == "document"


def test_media_with_reply():
    m = document()
    d = parse(media_message(1, 2, 8, "", m, reply_to=123456789))
    assert d.reply_to_id == 123456789
    assert d.media.file_name == "lease.pdf"


def test_media_message_keeps_sequence_numbers():
    m = document()
    d = parse(media_message(11, 12, 9, "", m))
    assert (d.in_seq_no, d.out_seq_no) == (11, 12)


def test_unknown_media_constructor_is_rejected():
    raw = bytearray(media_message(1, 2, 10, "", document()))
    marker = (0x6ABD9782).to_bytes(4, "little")
    at = bytes(raw).index(marker)
    raw[at:at + 4] = (0x11111111).to_bytes(4, "little")
    with pytest.raises(UnsupportedError):
        parse(bytes(raw))


def test_unknown_media_kind_is_rejected_on_write():
    m = Media(kind="hologram", key=os.urandom(32), iv=os.urandom(32), size=1)
    with pytest.raises(UnsupportedError):
        media_message(1, 2, 11, "", m)


def test_truncated_media_payload_is_rejected():
    raw = media_message(1, 2, 12, "", document())
    with pytest.raises(BadMessageError):
        parse(raw[:len(raw) - 40])


def test_text_messages_still_parse():
    d = parse(text_message(1, 2, 13, "hello"))
    assert d.text == "hello"
    assert d.has_media is False
    assert d.media is None
