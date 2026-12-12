"""Encrypted file transfer inside secret chats.

Every file gets its own one-time AES-256 key and IV, unrelated to the chat
key. The pair travels in the message body (decryptedMessageMediaDocument or
decryptedMessageMediaPhoto) while the ciphertext travels through
messages.sendEncryptedFile.
"""
import hashlib
import os
from dataclasses import dataclass
from typing import Callable, Optional

from ..crypto import ige_decrypt, ige_encrypt

KEY_SIZE = 32
IV_SIZE = 32
BLOCK = 16
PART_SIZE = 512 * 1024


class FileKeyError(ValueError):
    """The file key, IV or fingerprint is wrong."""


@dataclass(frozen=True)
class FileKey:
    """The one-time key material for one encrypted file."""

    key: bytes
    iv: bytes

    def __post_init__(self):
        if len(self.key) != KEY_SIZE:
            raise FileKeyError("file key must be 32 bytes")
        if len(self.iv) != IV_SIZE:
            raise FileKeyError("file iv must be 32 bytes")

    @property
    def fingerprint(self) -> int:
        digest = hashlib.md5(self.key + self.iv).digest()
        value = int.from_bytes(digest[0:4], "little") ^ int.from_bytes(digest[4:8], "little")
        return value

    def check(self, fingerprint: int) -> None:
        if self.fingerprint != fingerprint & 0xFFFFFFFF:
            raise FileKeyError("file key fingerprint does not match")


def new_file_key(rng: Callable[[int], bytes] = os.urandom) -> FileKey:
    """Two fresh 256 bit numbers, as the spec asks for."""
    return FileKey(rng(KEY_SIZE), rng(IV_SIZE))


def file_fingerprint(key: bytes, iv: bytes) -> int:
    return FileKey(key, iv).fingerprint


def fingerprint_signed(value: int) -> int:
    """The wire carries the fingerprint as a signed int32."""
    value &= 0xFFFFFFFF
    return value - (1 << 32) if value >= (1 << 31) else value


class IgeStream:
    """Infinite garble extension over a stream.

    IGE chains every block into the next one, so a file can be encrypted in
    parts as long as the chaining state carries across the parts: the next
    call takes the last ciphertext block and the last plaintext block as its
    iv. That is what lets a large file go up in 512 KB pieces without holding
    the whole thing in memory.
    """

    def __init__(self, key: bytes, iv: bytes, decrypt: bool = False):
        if len(key) != KEY_SIZE or len(iv) != IV_SIZE:
            raise FileKeyError("need a 32 byte key and a 32 byte iv")
        self._key = key
        self._iv = iv
        self._decrypt = decrypt
        self._buffer = b""
        self._count = 0

    @property
    def count(self) -> int:
        return self._count

    def _run(self, data: bytes) -> bytes:
        if self._decrypt:
            out = ige_decrypt(data, self._key, self._iv)
            self._iv = data[-BLOCK:] + out[-BLOCK:]
        else:
            out = ige_encrypt(data, self._key, self._iv)
            self._iv = out[-BLOCK:] + data[-BLOCK:]
        self._count += len(data)
        return out

    def update(self, data: bytes) -> bytes:
        if not data:
            return b""
        buf = self._buffer + data
        cut = len(buf) - (len(buf) % BLOCK)
        self._buffer = buf[cut:]
        if cut == 0:
            return b""
        return self._run(buf[:cut])

    def finish(self, pad: bool = True) -> bytes:
        if not self._buffer:
            return b""
        if not pad:
            raise FileKeyError("input is not a multiple of the block size")
        tail = self._buffer + os.urandom(BLOCK - len(self._buffer))
        self._buffer = b""
        return self._run(tail)


class FileEncryptor:
    """Encrypt one file part by part, with progress and cancellation."""

    def __init__(self, file_key: FileKey, part_size: int = PART_SIZE):
        self.file_key = file_key
        self.part_size = part_size
        self._stream = IgeStream(file_key.key, file_key.iv)
        self.parts = 0
        self.bytes_in = 0
        self.bytes_out = 0
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True

    def write(self, chunk: bytes) -> bytes:
        if self.cancelled:
            raise FileKeyError("transfer cancelled")
        out = self._stream.update(chunk)
        self.bytes_in += len(chunk)
        self.bytes_out += len(out)
        self.parts += 1
        return out

    def close(self) -> bytes:
        out = self._stream.finish()
        self.bytes_out += len(out)
        return out


class FileDecryptor:
    """The receiving side of :class:`FileEncryptor`."""

    def __init__(self, file_key: FileKey):
        self.file_key = file_key
        self._stream = IgeStream(file_key.key, file_key.iv, decrypt=True)
        self.bytes_in = 0
        self.bytes_out = 0
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True

    def write(self, chunk: bytes) -> bytes:
        if self.cancelled:
            raise FileKeyError("transfer cancelled")
        out = self._stream.update(chunk)
        self.bytes_in += len(chunk)
        self.bytes_out += len(out)
        return out


def encrypt_bytes(data: bytes, file_key: Optional[FileKey] = None) -> tuple:
    """Encrypt a whole file in memory. Returns (file key, ciphertext)."""
    key = file_key or new_file_key()
    enc = FileEncryptor(key)
    body = enc.write(data) + enc.close()
    return key, body


def decrypt_bytes(data: bytes, file_key: FileKey, size: Optional[int] = None) -> bytes:
    """Decrypt a whole file in memory, trimming the block padding."""
    dec = FileDecryptor(file_key)
    out = dec.write(data)
    if size is not None:
        if size > len(out):
            raise FileKeyError("ciphertext is shorter than the file size")
        out = out[:size]
    return out


def split_parts(data: bytes, part_size: int = PART_SIZE):
    for start in range(0, len(data), part_size):
        yield start // part_size, data[start:start + part_size]
