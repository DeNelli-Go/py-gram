"""Media upload and download on top of the raw ``upload`` methods.

Uploads split the file into 512 KB parts (``upload.saveFilePart``, or
``upload.saveBigFilePart`` past :data:`BIG_FILE_MIN`) and return the
``InputFile`` to attach to an ``InputMedia``. Downloads loop
``upload.getFile`` until a short chunk ends the file.
"""
from __future__ import annotations

import hashlib
import os
from typing import Optional, Union

from .errors import PygramError
from .raw import functions, types as raw

PART = 512 * 1024  # the largest part size upload.saveFilePart accepts
BIG_FILE_MIN = 10 * 1024 * 1024  # past this, upload.saveBigFilePart is required

Source = Union[str, os.PathLike, bytes, bytearray]


def read_source(source: Source, file_name: Optional[str]):
    if isinstance(source, (str, os.PathLike)):
        with open(source, "rb") as fh:
            return fh.read(), (file_name or os.path.basename(source))
    return bytes(source), (file_name or "file")


async def upload_file(client, source: Source, file_name: Optional[str] = None):
    """Upload ``source`` (a path or bytes) and return its ``InputFile``."""
    data, name = read_source(source, file_name)
    file_id = int.from_bytes(os.urandom(8), "little", signed=True)
    parts = [data[i:i + PART] for i in range(0, len(data), PART)] or [b""]
    big = len(data) > BIG_FILE_MIN
    for i, chunk in enumerate(parts):
        if big:
            ok = await client.invoke(functions.upload.SaveBigFilePart(
                file_id=file_id, file_part=i, file_total_parts=len(parts), bytes=chunk))
        else:
            ok = await client.invoke(functions.upload.SaveFilePart(file_id=file_id, file_part=i, bytes=chunk))
        if not ok:
            raise PygramError(f"the server refused part {i} of {name!r}")
    if big:
        return raw.InputFileBig(id=file_id, parts=len(parts), name=name)
    return raw.InputFile(id=file_id, parts=len(parts), name=name, md5_checksum=hashlib.md5(data).hexdigest())


async def download_file(client, location, out: Optional[Union[str, os.PathLike]] = None,
                        limit: int = PART) -> bytes:
    """Download the file at ``location``; write it to ``out`` when given and return the bytes."""
    chunks = []
    offset = 0
    while True:
        f = await client.invoke(functions.upload.GetFile(location=location, offset=offset, limit=limit))
        if isinstance(f, raw.upload.FileCdnRedirect):
            raise PygramError("CDN downloads are not supported yet")
        chunks.append(f.bytes)
        offset += len(f.bytes)
        if len(f.bytes) < limit:
            break
    data = b"".join(chunks)
    if out is not None:
        with open(out, "wb") as fh:
            fh.write(data)
    return data
