import os

import pytest

from pygram.crypto import factorize, ige_decrypt, ige_encrypt, kdf_v2, load_server_keys, rsa_pad, sha1, sha256
from pygram.crypto.rsa import ServerKey, fingerprint_of


def test_ige_round_trip_and_chaining():
    k, iv, pt = os.urandom(32), os.urandom(32), os.urandom(64)
    ct = ige_encrypt(pt, k, iv)
    assert ige_decrypt(ct, k, iv) == pt
    pt2 = bytes([pt[0] ^ 1]) + pt[1:]
    ct2 = ige_encrypt(pt2, k, iv)
    for i in range(4):  # a change in the first block changes every later block
        assert ct[i * 16:(i + 1) * 16] != ct2[i * 16:(i + 1) * 16]


KNOWN_IGE = "b6b23cb46d2f43de2c67fc9a3a9e35104fad6ed15177969c1cebc616bcfa482c"


def test_ige_known_answer():
    # The expected value was produced by an independent implementation (go-gram's
    # Go AES-IGE, which is checked against live Telegram servers).
    k = bytes(range(32))
    iv = bytes(range(32, 64))
    pt = bytes(range(64, 96))
    assert ige_encrypt(pt, k, iv).hex() == KNOWN_IGE



def test_ige_input_validation():
    with pytest.raises(ValueError):
        ige_encrypt(b"x" * 15, b"k" * 32, b"i" * 32)
    with pytest.raises(ValueError):
        ige_encrypt(b"x" * 16, b"k" * 16, b"i" * 32)


def test_factorize():
    for a, b in [(1229, 1231), (2147483647, 2147483629), (1000000007, 998244353), (3037000493, 3037000453)]:
        assert factorize(a * b) == tuple(sorted((a, b)))
    assert factorize(1118934197 * 1732160219) == (1118934197, 1732160219)
    assert factorize(2 * 1000003) == (2, 1000003)


def test_kdf_v2_directions_differ_and_lengths():
    key = bytes(range(256))
    mk = bytes(range(16))
    a = kdf_v2(key, mk, outgoing=True)
    b = kdf_v2(key, mk, outgoing=False)
    assert a != b and all(len(x) == 32 for x in a + b)
    # first output computed independently with hashlib
    import hashlib

    x = hashlib.sha256(mk + key[0:36]).digest()
    y = hashlib.sha256(key[40:76] + mk).digest()
    assert a[0] == x[0:8] + y[8:24] + x[24:32]


def test_server_keys_load_with_the_offered_fingerprint():
    ks = load_server_keys()
    assert len(ks) == 8
    assert all(k.n.bit_length() == 2048 and k.e == 65537 for k in ks)
    assert 0xC3B42B026CE86B21 in [k.fingerprint & (2**64 - 1) for k in ks]
    assert len({k.fingerprint for k in ks}) == 8


def test_rsa_pad_output_is_a_block_below_the_modulus():
    k = load_server_keys()[1]
    out = rsa_pad(os.urandom(100), k)
    assert len(out) == 256 and int.from_bytes(out, "big") < k.n
    with pytest.raises(ValueError):
        rsa_pad(os.urandom(145), k)


def test_hashes():
    assert sha1(b"a", b"bc").hex() == "a9993e364706816aba3e25717850c26c9cd0d89d"
    assert sha256(b"a", b"bc").hex() == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
