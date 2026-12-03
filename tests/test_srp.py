import hashlib
import os

from pygram.crypto.srp import _h, _pad, _salted, compute_check, password_hash
from pygram.raw import types

from .fake_server import DH_G, DH_PRIME

Algo = types.PasswordKdfAlgoSHA256SHA256PBKDF2HMACSHA512iter100000SHA256ModPow


def test_password_hash_is_deterministic_and_salted():
    a = password_hash("secret", b"s1" * 16, b"s2" * 16)
    assert a == password_hash("secret", b"s1" * 16, b"s2" * 16)
    assert a != password_hash("Secret", b"s1" * 16, b"s2" * 16) and len(a) == 32


def test_srp_proof_matches_a_server_side_verifier():
    """Play the server: from the stored verifier, derive the same session key and M1."""
    p, g = DH_PRIME, DH_G
    algo = Algo(salt1=os.urandom(40), salt2=os.urandom(16), g=g, p=p.to_bytes(256, "big"))
    x = int.from_bytes(password_hash("hunter2", algo.salt1, algo.salt2), "big")
    v = pow(g, x, p)
    k = int.from_bytes(_h(_pad(p), _pad(g)), "big")
    b = int.from_bytes(os.urandom(256), "big")
    big_b = (k * v + pow(g, b, p)) % p
    srp_id, A, m1 = compute_check(algo, _pad(big_b), 99, "hunter2")
    a_int = int.from_bytes(A, "big")
    u = int.from_bytes(_h(A, _pad(big_b)), "big")
    s = pow(a_int * pow(v, u, p) % p, b, p)
    key = _h(_pad(s))
    xor = bytes(i ^ j for i, j in zip(_h(_pad(p)), _h(_pad(g))))
    assert srp_id == 99
    assert m1 == _h(xor, _h(algo.salt1), _h(algo.salt2), A, _pad(big_b), key)
    # a wrong password gives a different proof
    assert compute_check(algo, _pad(big_b), 99, "wrong")[2] != m1
