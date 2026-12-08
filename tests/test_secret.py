"""Port of go-gram's secret package tests."""
import pytest

from pygram.secret import dh, wire
from pygram.secret import crypt as scrypt
from pygram.secret.chat import (AbortError, Chat, DuplicateError, GapError,
                                State, StateError)
from pygram.secret.wire import Action, UnsupportedError, parse, service_message, text_message

PRIME_HEX = ("C71CAEB9C6B1C9048E6C522F70F13F73980D40238E3E21C14934D037563D930F"
             "48198A0AA7C14058229493D22530F4DBFA336F6E0AC925139543AED44CCE7C3720"
             "FD51F69458705AC68CD4FE6B6B13ABDC9746512969328454F18FAF8C595F642477"
             "FE96BB2A941D5BCD1D4AC8CC49880708FA9B378E3C4F3A9060BEE67CF9A4A4A69"
             "5811051907E162753B56B0F6B410DBA74D8A84B2A14B3144E0EF1284754FD17ED"
             "950D5965B4B9DD46582DB1178D169C6BC465B0D6FF9CA3928FEF5B9AE4E418FC1"
             "5E83EBEA0F87FA9FF5EED70050DED2849F47BF959D956850CE929851F0D8115F6"
             "35B105EE2E4E15D04B2454BF6F4FADF034B10403119CD8E3B92FCC5B")


def params():
    p = int(PRIME_HEX, 16).to_bytes(256, "big")
    for g in (2, 3, 4, 5, 6, 7):
        try:
            dh.check_params(p, g)
            return p, g
        except dh.BadDHError:
            continue
    raise AssertionError("no valid generator for the test prime")


def test_fingerprint_vector():
    k = bytes(range(256))
    # Computed independently: struct.unpack('<q', sha1(key)[-8:]).
    assert dh.fingerprint(k) == -3972359982579920590


def test_key_schedule_vector():
    k = bytes(range(256))
    mk = bytes(range(100, 116))
    want = {
        0: ("d9aae4a5c4ff018239c0733db44a8a51c5c188b8dfc0df350f270b9206b16208",
            "2d702f30e5306a5c0cfbc8baa20ba3aebd7268f29a3244e70f55a704cd16d992"),
        8: ("71dfdcf2114c69315a5ebfd836e88f55dd64937ef04206428fccd2d7ad58959a",
            "dd9d9e6e16bf9f51252a8125b9ac54b3aec76024b4260d44a5de711087d15975"),
    }
    for x, (ak_hex, iv_hex) in want.items():
        ak, iv = scrypt._derive_key_iv(k, mk, x)
        assert ak.hex() == ak_hex
        assert iv.hex() == iv_hex


def test_dh_agreement():
    p, g = params()
    a, b = dh.new_exponent(), dh.new_exponent()
    ga, gb = dh.public(p, g, a), dh.public(p, g, b)
    dh.check_public(p, ga)
    ka, kb = dh.shared_key(p, gb, a), dh.shared_key(p, ga, b)
    assert ka == kb
    assert dh.fingerprint(ka) == dh.fingerprint(kb)


def test_check_public_rejects():
    p, _ = params()
    pp = int.from_bytes(p, "big")
    bad = [1, pp - 1, 12345, pp - 99]  # too small, p-1, below margin, too close to p
    for v in bad:
        with pytest.raises(dh.BadDHError):
            dh.check_public(p, v.to_bytes(256, "big"))


def test_check_params_rejects():
    p, g = params()
    with pytest.raises(dh.BadDHError):
        dh.check_params(p, 9)
    with pytest.raises(dh.BadDHError):
        dh.check_params(p[:-1], g)
    even = bytearray(p)
    even[-1] &= ~1
    with pytest.raises(dh.BadDHError):
        dh.check_params(bytes(even), g)


def test_encrypt_round_trip_both_directions():
    k = bytes(((i * 7 + 3) & 0xFF) for i in range(256))
    msg = text_message(1, 0, 42, "hello secret")
    for orig in (True, False):
        ct = scrypt.encrypt(k, orig, msg)
        assert (len(ct) - 24) % 16 == 0
        assert len(ct) - 24 >= 4 + len(msg) + 12
        assert scrypt.decrypt(k, orig, ct) == msg
        with pytest.raises(scrypt.BadMessageError):
            scrypt.decrypt(k, not orig, ct)


def test_decrypt_rejects_tampering():
    k = bytearray(256)
    k[0], k[100] = 1, 2
    k = bytes(k)
    ct = scrypt.encrypt(k, True, text_message(0, 1, 7, "x"))
    for i in (3, 10, 30, len(ct) - 1):
        c = bytearray(ct)
        c[i] ^= 0x40
        with pytest.raises(scrypt.BadMessageError):
            scrypt.decrypt(k, True, bytes(c))
    with pytest.raises(scrypt.BadMessageError):
        scrypt.decrypt(k, True, ct[:30])
    other = bytearray(256)
    other[0] = 9
    with pytest.raises(scrypt.FingerprintError):
        scrypt.decrypt(bytes(other), True, ct)


def test_wire_round_trip():
    long_text = "é" * 400  # longer than 253 bytes: 4 byte TL length
    b = text_message(3, 5, -77, long_text, ttl=30, reply_to=99, silent=True)
    d = parse(b)
    assert d.text == long_text and d.random_id == -77 and d.ttl == 30
    assert d.reply_to_id == 99 and d.silent
    assert d.in_seq_no == 3 and d.out_seq_no == 5 and d.layer == wire.LAYER
    for a in [Action("resend", start_seq=4, end_seq=8),
              Action("notify_layer", layer=73),
              Action("typing", typing=True),
              Action("read", ids=[1, -2, 3]),
              Action("delete", ids=[9]),
              Action("screenshot", ids=[5, 6]),
              Action("flush"), Action("ttl", ttl=60), Action("noop")]:
        d = parse(service_message(1, 2, 11, a))
        assert d.service is not None and d.service.kind == a.kind
        if a.kind == "read":
            assert d.service.ids == [1, -2, 3]
        if a.kind == "resend":
            assert (d.service.start_seq, d.service.end_seq) == (4, 8)
    with pytest.raises(UnsupportedError):
        service_message(0, 0, 1, Action("bogus"))
    with pytest.raises(Exception):
        parse(b[:20])


def pair():
    """Two ready chats through the full handshake."""
    p, g = params()
    a, ga = Chat.new_request(p, g, 222)
    assert a.state == State.WAITING
    b = Chat.new_incoming(5, 777, 111, p, g, ga)
    assert b.state == State.REQUESTED
    gb, fp = b.accept(p, g)
    a.confirm(5, 777, p, gb, fp)
    assert a.state == b.state == State.READY
    assert a.fingerprint == b.fingerprint
    return a, b


def send(c: Chat, text: str) -> bytes:
    return c.seal(lambda i, o: text_message(i, o, len(text), text))


def test_handshake_and_conversation():
    a, b = pair()
    for text in ("one", "two", "three"):
        d = b.open(send(a, text))
        assert d.text == text
        d = a.open(send(b, "re " + text))
        assert d.text == "re " + text


def test_state_machine_rejects_bad_transitions():
    p, g = params()
    a, ga = Chat.new_request(p, g, 1)
    with pytest.raises(StateError):
        a.accept(p, g)
    with pytest.raises(StateError):
        a.seal(lambda i, o: b"")
    with pytest.raises(StateError):
        a.open(b"x")
    b = Chat.new_incoming(1, 2, 3, p, g, ga)
    with pytest.raises(StateError):
        b.confirm(1, 2, p, ga, 0)
    b.discard()
    with pytest.raises(StateError):
        b.accept(p, g)
    assert b.state == State.DISCARDED
    with pytest.raises(dh.BadDHError):
        Chat.new_incoming(1, 2, 3, p, g, b"\x01\x02\x03")


def test_fingerprint_mismatch_discards():
    p, g = params()
    a, ga = Chat.new_request(p, g, 1)
    b = Chat.new_incoming(1, 2, 3, p, g, ga)
    gb, fp = b.accept(p, g)
    with pytest.raises(scrypt.FingerprintError):
        a.confirm(1, 2, p, gb, fp + 1)
    assert a.state == State.DISCARDED


def test_sequence_duplicate_gap_and_abort():
    a, b = pair()
    m0, m1, m2 = send(a, "m0"), send(a, "m1"), send(a, "m2")
    b.open(m0)
    with pytest.raises(DuplicateError):
        b.open(m0)
    with pytest.raises(GapError) as exc:
        b.open(m2)  # m1 missing
    # a initiated: its out_seq_no for m1 is 2*1+1 = 3, and m2 carries 5.
    assert exc.value.start == 3 and exc.value.end == 3
    b.open(m1)  # filling the gap
    b.open(m2)
    own = send(b, "mine")  # reflection: b's own message must not be accepted by b
    with pytest.raises(Exception):
        b.open(own)


def test_parity_abort():
    a, b = pair()
    # A message with the wrong out_seq_no parity must abort.
    bad = a.seal(lambda i, o: text_message(i, o + 1, 1, "x"))
    with pytest.raises(AbortError):
        b.open(bad)


def test_notify_layer_raises_remote():
    a, b = pair()
    assert b.remote == 46
    payload, _ = a.seal_service(Action("notify_layer", layer=101))
    d = b.open(payload)
    assert d.service is not None and b.remote == 101


def test_snapshot_restore():
    a, b = pair()
    b.open(send(a, "before save"))
    b2 = Chat.restore(b.snapshot())
    assert b2.state == State.READY and b2.fingerprint == b.fingerprint
    d = b2.open(send(a, "after restore"))
    assert d.text == "after restore"
    b2.open(send(a, "x"))
    # waiting and requested chats survive a restart too
    p, g = params()
    w, ga = Chat.new_request(p, g, 9)
    w2 = Chat.restore(w.snapshot())
    assert w2.state == State.WAITING
    r = Chat.new_incoming(3, 4, 5, p, g, ga)
    r2 = Chat.restore(r.snapshot())
    assert r2.state == State.REQUESTED
    r2.accept(p, g)  # restored requested chat can still accept
    with pytest.raises(ValueError):
        Chat.restore({"id": 0, "access_hash": 0, "user_id": 0, "initiator": True,
                      "state": "ready", "key": "AAAA", "fingerprint": 0,
                      "in_raw": 0, "out_raw": 0, "remote": 46})
