import hashlib
import os

import pytest

from pygram.crypto import ige_decrypt, ige_encrypt
from pygram.secret.files import (
    BLOCK,
    PART_SIZE,
    FileDecryptor,
    FileEncryptor,
    FileKey,
    FileKeyError,
    IgeStream,
    decrypt_bytes,
    encrypt_bytes,
    file_fingerprint,
    new_file_key,
    split_parts,
)


def test_new_file_key_uses_32_byte_parts():
    key = new_file_key()
    assert len(key.key) == 32
    assert len(key.iv) == 32
    assert key.key != key.iv


def test_new_file_key_is_random():
    a = new_file_key()
    b = new_file_key()
    assert a != b


def test_key_material_is_validated():
    with pytest.raises(FileKeyError):
        FileKey(b"short", os.urandom(32))
    with pytest.raises(FileKeyError):
        FileKey(os.urandom(32), b"short")


def test_fingerprint_matches_the_documented_formula():
    key = FileKey(bytes(range(32)), bytes(range(32, 64)))
    digest = hashlib.md5(key.key + key.iv).digest()
    expected = int.from_bytes(digest[0:4], "little") ^ int.from_bytes(digest[4:8], "little")
    assert key.fingerprint == expected
    assert file_fingerprint(key.key, key.iv) == expected


def test_fingerprint_check_rejects_the_wrong_key():
    key = new_file_key()
    key.check(key.fingerprint)
    with pytest.raises(FileKeyError):
        key.check(key.fingerprint ^ 1)


def test_round_trip_of_an_exact_block_multiple():
    data = os.urandom(4096)
    key, cipher = encrypt_bytes(data)
    assert len(cipher) == len(data)
    assert decrypt_bytes(cipher, key, len(data)) == data


def test_round_trip_pads_and_trims():
    data = os.urandom(1001)
    key, cipher = encrypt_bytes(data)
    assert len(cipher) == 1008
    assert decrypt_bytes(cipher, key, len(data)) == data


def test_round_trip_of_an_empty_file():
    key, cipher = encrypt_bytes(b"")
    assert cipher == b""
    assert decrypt_bytes(cipher, key, 0) == b""


def test_ciphertext_differs_from_plaintext():
    data = b"a" * 512
    key, cipher = encrypt_bytes(data)
    assert cipher != data
    assert data not in cipher


def test_streaming_matches_one_shot():
    data = os.urandom(20000)
    key = new_file_key()
    _, one_shot = encrypt_bytes(data, key)
    enc = FileEncryptor(key)
    parts = [enc.write(data[i:i + 1000]) for i in range(0, len(data), 1000)]
    parts.append(enc.close())
    assert b"".join(parts) == one_shot


def test_streaming_handles_unaligned_chunks():
    data = os.urandom(1000)
    key = new_file_key()
    enc = FileEncryptor(key)
    parts = [enc.write(data[i:i + 7]) for i in range(0, len(data), 7)]
    parts.append(enc.close())
    cipher = b"".join(parts)
    assert len(cipher) == 1008
    assert decrypt_bytes(cipher, key, len(data)) == data


def test_decryptor_matches_the_encryptor_part_by_part():
    data = os.urandom(3000)
    key = new_file_key()
    enc = FileEncryptor(key)
    dec = FileDecryptor(key)
    out = []
    for start in range(0, len(data), 500):
        chunk = data[start:start + 500]
        out.append(dec.write(enc.write(chunk)))
    out.append(dec.write(enc.close()))
    assert b"".join(out)[:len(data)] == data


def test_ige_stream_matches_the_primitive():
    key = os.urandom(32)
    iv = os.urandom(32)
    data = os.urandom(160)
    stream = IgeStream(key, iv)
    assert stream.update(data) == ige_encrypt(data, key, iv)


def test_ige_stream_rejects_bad_material():
    with pytest.raises(FileKeyError):
        IgeStream(b"short", os.urandom(32))
    with pytest.raises(FileKeyError):
        IgeStream(os.urandom(32), b"short")


def test_ige_stream_requires_alignment_without_padding():
    stream = IgeStream(os.urandom(32), os.urandom(32))
    stream.update(b"x")
    with pytest.raises(FileKeyError):
        stream.finish(pad=False)


def test_cancel_stops_the_transfer():
    key = new_file_key()
    enc = FileEncryptor(key)
    enc.write(b"a" * 64)
    enc.cancel()
    with pytest.raises(FileKeyError):
        enc.write(b"b" * 64)
    dec = FileDecryptor(key)
    dec.cancel()
    with pytest.raises(FileKeyError):
        dec.write(b"b" * 64)


def test_progress_counters():
    data = os.urandom(2048)
    key = new_file_key()
    enc = FileEncryptor(key)
    enc.write(data[:1024])
    enc.write(data[1024:])
    enc.close()
    assert enc.bytes_in == 2048
    assert enc.bytes_out == 2048
    assert enc.parts == 2


def test_split_parts_covers_the_file():
    data = os.urandom(PART_SIZE * 2 + 100)
    parts = list(split_parts(data))
    assert len(parts) == 3
    assert parts[0][0] == 0
    assert len(parts[0][1]) == PART_SIZE
    assert b"".join(p[1] for p in parts) == data


def test_decrypt_rejects_short_ciphertext():
    key, cipher = encrypt_bytes(b"x" * 64)
    with pytest.raises(FileKeyError):
        decrypt_bytes(cipher, key, 4096)


def test_wrong_key_does_not_return_the_plaintext():
    data = os.urandom(256)
    key, cipher = encrypt_bytes(data)
    other = new_file_key()
    assert decrypt_bytes(cipher, other, len(data)) != data


def test_decrypt_of_tampered_ciphertext_is_not_silent():
    data = os.urandom(256)
    key, cipher = encrypt_bytes(data)
    tampered = bytearray(cipher)
    tampered[BLOCK] ^= 0xFF
    assert bytes(decrypt_bytes(bytes(tampered), key, len(data))) != data
