import gzip
import struct

import pytest

from pygram.raw import Reader, functions, loads, schema, types
from pygram.raw.tl import decode_result, parse_schema, w_bytes


def test_published_constructor_ids():
    assert functions.ReqPqMulti._ctor.id == 0xBE7E8EF1
    assert functions.Ping._ctor.id == 0x7ABE77EC
    assert types.ResPQ._ctor.id == 0x05162463
    assert types.InputPeerSelf._ctor.id == 0x7DA07EC9
    assert functions.help.GetConfig._ctor.id == 0xC4F9186B


def test_schema_size_and_lookup():
    s = schema()
    assert len(s.all) > 2000
    assert s.by_id[0x7ABE77EC].name == "ping"


def test_string_and_bytes_encoding():
    assert w_bytes(b"") == b"\x00\x00\x00\x00"
    assert w_bytes(b"abc") == b"\x03abc"
    assert w_bytes(b"abcd") == b"\x04abcd\x00\x00\x00"
    long = b"z" * 300
    enc = w_bytes(long)
    assert enc[:4] == b"\xfe\x2c\x01\x00" and len(enc) % 4 == 0
    assert Reader(enc).bytes() == long
    assert Reader(w_bytes(b"x" * 253)).bytes() == b"x" * 253


def test_round_trip_with_flags_vectors_and_nesting():
    m = types.Message(id=7, peer_id=types.PeerUser(user_id=99), date=1700000000, message="héllo",
                      out=True, silent=True, reply_to=None)
    assert loads(m.write()) == m
    u = types.UpdateNewMessage(message=m, pts=5, pts_count=1)
    assert loads(u.write()) == u
    up = types.Updates(updates=[u], users=[], chats=[], date=1, seq=2)
    assert loads(up.write()) == up


def test_flag_bits_set_only_for_present_fields():
    a = types.Message(id=1, peer_id=types.PeerUser(user_id=1), date=1, message="")
    b = types.Message(id=1, peer_id=types.PeerUser(user_id=1), date=1, message="", out=True)
    assert a.write() != b.write()
    assert struct.unpack("<I", b.write()[4:8])[0] & 2  # out is flags.1


def test_true_flag_costs_no_bytes():
    a = types.Message(id=1, peer_id=types.PeerUser(user_id=1), date=1, message="")
    b = types.Message(id=1, peer_id=types.PeerUser(user_id=1), date=1, message="", out=True)
    assert len(a.write()) == len(b.write())


def test_bool_and_double_and_long():
    p = functions.Ping(ping_id=-5)
    assert loads(p.write()).ping_id == -5
    r = loads(functions.messages.SetTyping(peer=types.InputPeerSelf(), action=types.SendMessageTypingAction()).write())
    assert isinstance(r.action, types.SendMessageTypingAction)


def test_vectors_of_scalars_need_the_declared_type():
    body = struct.pack("<Ii", 0x1CB5C415, 2) + struct.pack("<qq", 1, -2)
    assert decode_result(body, "Vector<long>") == [1, -2]
    gz = struct.pack("<I", 0x3072CFA1) + w_bytes(gzip.compress(body))
    assert decode_result(gz, "Vector<long>") == [1, -2]
    strs = struct.pack("<Ii", 0x1CB5C415, 1) + w_bytes(b"hi")
    assert decode_result(strs, "Vector<string>") == ["hi"]


def test_unknown_field_and_constructor_are_rejected():
    with pytest.raises(TypeError):
        types.PeerUser(nope=1)
    with pytest.raises(ValueError):
        loads(struct.pack("<I", 0x12345678))
    with pytest.raises(ValueError):
        Reader(b"\x01\x02").int()


def test_int128_and_int256_lengths_checked():
    with pytest.raises(ValueError):
        functions.ReqPqMulti(nonce=b"short").write()


def test_parse_schema_handles_flags_and_generic_lines():
    cs = parse_schema("---types---\nfoo#00000001 flags:# a:flags.0?int b:flags.1?true c:string = Foo;\n---functions---\nbar.baz#00000002 x:Vector<long> = Vector<long>;")
    foo, bar = cs
    assert [(p.name, p.flag_field, p.flag_bit) for p in foo.params] == [("flags", None, None), ("a", "flags", 0), ("b", "flags", 1), ("c", None, None)]
    assert bar.is_method and bar.namespace == "bar" and bar.class_name == "Baz"
    with pytest.raises(ValueError):
        parse_schema("not a schema line")


def test_namespaces_resolve_and_complain():
    assert functions.messages.SendMessage.QUALNAME == "functions.messages.SendMessage"
    assert types.messages.Dialogs  # nested namespace on the types side
    with pytest.raises(AttributeError):
        functions.messages.NoSuchThing


def test_a_field_named_self_does_not_clash_with_the_constructor_argument():
    from pygram.raw import loads, types
    u = types.User(id=1, self=True, first_name="A")
    assert loads(u.write()).self is True


def test_namespaced_boxed_field_type_round_trips():
    from pygram.raw import loads, types
    s = types.auth.SentCode(type=types.auth.SentCodeTypeApp(length=5), phone_code_hash="H")
    assert loads(s.write()).type.length == 5
