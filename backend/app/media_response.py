"""Verify before sending headers. Serve only the exact bytes that passed integrity checks."""

import re
from collections.abc import Callable
from hashlib import sha256
from tempfile import TemporaryFile
from typing import BinaryIO

from fastapi import Request, Response
from fastapi.responses import StreamingResponse

from app.integrations.storage import StorageAdapter

CHUNK = 1024 * 1024
PRIVATE = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def checked_copy(
    store: StorageAdapter, key: str, size: int, digest: str, target: BinaryIO | None = None
) -> None:
    """A null target checks integrity without retaining media (e.g. an approval)."""
    if type(size) is not int or size <= 0:
        raise ValueError("Invalid media size")
    hashed = sha256()
    remaining = size
    with store.open(key) as source:
        while remaining:
            chunk = source.read(min(CHUNK, remaining))
            if not chunk:
                raise ValueError("Truncated media")
            remaining -= len(chunk)
            hashed.update(chunk)
            if target is not None:
                target.write(chunk)
        if source.read(1) or hashed.hexdigest() != digest:
            raise ValueError("Media does not match metadata")


class FileStream(StreamingResponse):
    """Own the temporary file even if the client disconnects before the first chunk."""

    def __init__(self, stream: BinaryIO, length: int, **kwargs):
        self.stream = stream

        def chunks():
            remaining = length
            while remaining:
                data = stream.read(min(remaining, CHUNK))
                if not data:
                    raise OSError("Unexpected end of verified media")
                remaining -= len(data)
                yield data

        super().__init__(chunks(), **kwargs)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.stream.close()


def media_response(
    request: Request | None,
    write: Callable[[BinaryIO], None],
    media_type: str = "video/mp4",
    *,
    disposition: str | None = None,
) -> Response:
    # A disk snapshot also prevents an in-place mutation between verification and delivery.
    stream = TemporaryFile()
    try:
        write(stream)
        size = stream.seek(0, 2)
        headers = dict(PRIVATE)
        if disposition:
            headers["Content-Disposition"] = disposition
        status, start, end = 200, 0, size - 1
        if request:
            headers["Accept-Ranges"] = "bytes"
            match = re.fullmatch(
                r"bytes=([0-9]{0,12})-([0-9]{0,12})", request.headers.get("range", "")
            )
            if request.method == "GET" and match and any(match.groups()):
                left, right = match.groups()
                if left:
                    start, end = int(left), min(int(right or size), size - 1)
                else:
                    start = max(0, size - int(right))
                if start > end:
                    stream.close()
                    headers["Content-Range"] = f"bytes */{size}"
                    return Response(status_code=416, headers=headers)
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
                status = 206
        length = end - start + 1
        headers["Content-Length"] = str(length)
        if request and request.method == "HEAD":
            stream.close()
            return Response(media_type=media_type, headers=headers)
        stream.seek(start)
        return FileStream(
            stream, length, status_code=status, media_type=media_type, headers=headers
        )
    except BaseException:
        stream.close()
        raise
