"""A small in-process Telegram server: key exchange and an encrypted session.

It only speaks as much MTProto as the tests need. It signs with a throwaway
RSA key, so the client under test is given that key through ``keys=``.
"""
from __future__ import annotations

import asyncio
import gzip
import os
import struct
from typing import List

from cryptography.hazmat.primitives.asymmetric import rsa

from pygram.crypto import ige_decrypt, ige_encrypt, kdf_v2, sha1, sha256
from pygram.crypto.rsa import ServerKey, fingerprint_of
from pygram.raw import Reader, functions, read_object, types
from pygram.raw.tl import VECTOR_ID, w_bytes

DH_PRIME = int("C71CAEB9C6B1C9048E6C522F70F13F73980D40238E3E21C14934D037563D930F48198A0AA7C14058229493D22530F4DBFA336F6E0AC925139543AED44CCE7C3720FD51F69458705AC68CD4FE6B6B13ABDC9746512969328454F18FAF8C595F642477FE96BB2A941D5BCD1D4AC8CC49880708FA9B378E3C4F3A9060BEE67CF9A4A4A695811051907E162753B56B0F6B410DBA74D8A84B2A14B3144E0EF1284754FD17ED950D5965B4B9DD46582DB1178D169C6BC465B0D6FF9CA3928FEF5B9AE4E418FC15E83EBEA0F87FA9FF5EED70050DED2849F47BF959D956850CE929851F0D8115F635B105EE2E4E15D04B2454BF6F4FADF034B10403119CD8E3B92FCC5B", 16)
DH_G = next(g for g in (2, 3, 4, 5, 6, 7) if __import__("pygram.session.auth", fromlist=["x"]).is_safe_prime(DH_PRIME, g))
P_, Q_ = 1118934197, 1732160219  # primes, as the server's pq


class FakeServer:
    def __init__(self):
        self.priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        nums = self.priv.private_numbers()
        self.n, self.d = nums.public_numbers.n, nums.d
        self.key = ServerKey(self.n, 65537, fingerprint_of(self.n, 65537), legacy=False)
        self.auth_key = b""
        self.salt = 0
        self.session_id = None
        self.seen: List[object] = []
        self.acked: List[int] = []
        self.bad_salt_once = False
        self.updates_with_next = False
        self.push_with_next: List[bytes] = []  # extra payloads pushed with the next response
        self.legacy_padding = False
        self.handlers = {}  # request class -> fn(request) -> TL object | (code, message)
        self.inits = 0
        self._srv = None
        self._seq = 0
        self._last_mid = 0
        self.port = 0

    async def start(self):
        self._srv = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self._srv.sockets[0].getsockname()[1]

    async def stop(self):
        self._srv.close()
        await self._srv.wait_closed()

    # ---- framing ----
    async def _recv(self, r):
        n = struct.unpack("<I", await r.readexactly(4))[0]
        return await r.readexactly(n)

    async def _send(self, w, payload):
        w.write(struct.pack("<I", len(payload)) + payload)
        await w.drain()

    def _mid(self):
        import time

        m = (int(time.time()) << 32) | 1
        self._last_mid = max(m, self._last_mid + 4)
        return self._last_mid

    async def _plain_reply(self, w, body):
        await self._send(w, b"\x00" * 8 + struct.pack("<qI", self._mid(), len(body)) + body)

    # ---- key exchange ----
    def _rsa_decrypt(self, enc: bytes) -> bytes:
        m = pow(int.from_bytes(enc, "big"), self.d, self.n).to_bytes(256, "big")
        if self.legacy_padding:
            rd = Reader(m[1:][20:])
            obj = read_object(rd)
            assert sha1(m[1:][20:20 + rd.tell()]) == m[1:21]
            return m[1:][20:20 + rd.tell()]
        xor, aes = m[:32], m[32:]
        temp_key = bytes(a ^ b for a, b in zip(xor, sha256(aes)))
        with_hash = ige_decrypt(aes, temp_key, b"\x00" * 32)
        padded = with_hash[:192][::-1]
        assert sha256(temp_key, padded) == with_hash[192:]
        return padded

    async def _client(self, r, w):
        try:
            assert await r.readexactly(4) == b"\xee\xee\xee\xee"
            await self._exchange(r, w)
            await self._serve(r, w)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            w.close()

    async def _read_plain(self, r):
        p = await self._recv(r)
        n = struct.unpack("<I", p[16:20])[0]
        return read_object(Reader(p[20:20 + n]))

    async def _exchange(self, r, w):
        req = await self._read_plain(r)
        assert isinstance(req, functions.ReqPqMulti)
        server_nonce = os.urandom(16)
        pq = (P_ * Q_).to_bytes(8, "big")
        await self._plain_reply(w, types.ResPQ(nonce=req.nonce, server_nonce=server_nonce, pq=pq,
                                               server_public_key_fingerprints=[self.key.fingerprint]).write())
        req = await self._read_plain(r)
        assert isinstance(req, functions.ReqDHParams)
        inner = read_object(Reader(self._rsa_decrypt(req.encrypted_data)))
        assert isinstance(inner, types.PQInnerDataDc) and inner.server_nonce == server_nonce
        assert int.from_bytes(inner.p, "big") == P_ and int.from_bytes(inner.q, "big") == Q_
        new_nonce = inner.new_nonce
        tmp_key = sha1(new_nonce, server_nonce) + sha1(server_nonce, new_nonce)[:12]
        tmp_iv = sha1(server_nonce, new_nonce)[12:20] + sha1(new_nonce, new_nonce) + new_nonce[:4]
        a = int.from_bytes(os.urandom(256), "big")
        ga = pow(DH_G, a, DH_PRIME)
        import time

        ans = types.ServerDHInnerData(nonce=req.nonce, server_nonce=server_nonce, g=DH_G,
                                      dh_prime=DH_PRIME.to_bytes(256, "big"), g_a=ga.to_bytes(256, "big"),
                                      server_time=int(time.time())).write()
        blob = sha1(ans) + ans
        blob += os.urandom((-len(blob)) % 16)
        await self._plain_reply(w, types.ServerDHParamsOk(nonce=req.nonce, server_nonce=server_nonce,
                                                          encrypted_answer=ige_encrypt(blob, tmp_key, tmp_iv)).write())
        req = await self._read_plain(r)
        assert isinstance(req, functions.SetClientDHParams)
        dec = ige_decrypt(req.encrypted_data, tmp_key, tmp_iv)
        rd = Reader(dec[20:])
        cd = read_object(rd)
        assert sha1(dec[20:20 + rd.tell()]) == dec[:20]
        assert isinstance(cd, types.ClientDHInnerData)
        self.auth_key = pow(int.from_bytes(cd.g_b, "big"), a, DH_PRIME).to_bytes(256, "big")
        self.salt = struct.unpack("<q", bytes(x ^ y for x, y in zip(new_nonce[:8], server_nonce[:8])))[0]
        nnh = sha1(new_nonce, b"\x01", sha1(self.auth_key)[:8])[4:]
        await self._plain_reply(w, types.DhGenOk(nonce=req.nonce, server_nonce=server_nonce, new_nonce_hash1=nnh).write())

    # ---- encrypted session ----
    def _enc(self, body: bytes, content: bool = True) -> bytes:
        seq = self._seq * 2 + (1 if content else 0)
        if content:
            self._seq += 1
        plain = struct.pack("<qqqii", self.salt, self.session_id or 0, self._mid(), seq, len(body)) + body
        plain += os.urandom(12 + (-(len(plain) + 12)) % 16)
        mk = sha256(self.auth_key[96:128], plain)[8:24]
        k, iv = kdf_v2(self.auth_key, mk, outgoing=False)
        return sha1(self.auth_key)[-8:] + mk + ige_encrypt(plain, k, iv)

    async def _serve(self, r, w):
        while True:
            frame = await self._recv(r)
            mk = frame[8:24]
            k, iv = kdf_v2(self.auth_key, mk, outgoing=True)
            plain = ige_decrypt(frame[24:], k, iv)
            assert sha256(self.auth_key[88:120], plain)[8:24] == mk, "client msg_key wrong"
            salt, sid, mid, seq, n = struct.unpack("<qqqii", plain[:32])
            assert 12 <= len(plain) - 32 - n <= 1024
            self.session_id = sid
            body = plain[32:32 + n]
            if self.bad_salt_once and salt != 0x1234:
                self.bad_salt_once = False
                self.salt = 0x1234
                await self._send(w, self._enc(types.BadServerSalt(bad_msg_id=mid, bad_msg_seqno=seq, error_code=48,
                                                                   new_server_salt=0x1234).write(), False))
                continue
            await self._handle(w, mid, body)

    async def _handle(self, w, mid, body):
        obj = read_object(Reader(body))
        if isinstance(obj, types.MsgsAck):
            self.acked += obj.msg_ids
            return
        while isinstance(obj, (functions.InvokeWithLayer, functions.InitConnection)):
            self.inits += isinstance(obj, functions.InitConnection)
            obj = obj.query
        self.seen.append(obj)
        out = []
        h = self.handlers.get(type(obj))
        if h is not None:
            r = h(obj)
            if isinstance(r, tuple):
                out.append(struct.pack("<Iq", 0xF35C6D01, mid) + struct.pack("<I", 0x2144CA19) + struct.pack("<i", r[0]) + w_bytes(r[1].encode()))
            else:
                out.append(self._result(mid, r.write() if hasattr(r, "write") else r))
        elif isinstance(obj, functions.Ping):
            out.append(types.Pong(msg_id=mid, ping_id=obj.ping_id).write())
        elif isinstance(obj, functions.help.GetNearestDc):
            out.append(self._result(mid, types.NearestDc(country="IN", this_dc=2, nearest_dc=4).write()))
        elif isinstance(obj, functions.account.GetPassword):
            out.append(struct.pack("<Iq", 0xF35C6D01, mid) + struct.pack("<I", 0x2144CA19) + struct.pack("<i", 420) + w_bytes(b"FLOOD_WAIT_3"))
        elif isinstance(obj, functions.messages.ReceivedQueue):
            vec = struct.pack("<I", VECTOR_ID) + struct.pack("<i", 3) + b"".join(struct.pack("<q", x) for x in (7, -8, 9))
            out.append(struct.pack("<Iq", 0xF35C6D01, mid) + struct.pack("<I", 0x3072CFA1) + w_bytes(gzip.compress(vec)))
        if self.updates_with_next or self.push_with_next:
            extra = list(self.push_with_next)
            self.push_with_next = []
            if self.updates_with_next:
                self.updates_with_next = False
                extra.append(types.UpdatesTooLong().write())
            msgs = [(self._mid(), 1, o) for o in out] + [(self._mid(), 1, o) for o in extra]
            cont = struct.pack("<Ii", 0x73F1F8DC, len(msgs)) + b"".join(
                struct.pack("<qii", m, s, len(b)) + b for m, s, b in msgs)
            out = [cont]
        for b in out:
            await self._send(w, self._enc(b))

    @staticmethod
    def _result(mid, body):
        return struct.pack("<Iq", 0xF35C6D01, mid) + body
