"""Single-range reads for bounded, already integrity-checked media."""

import re

from fastapi import Request, Response

PRIVATE = {
    "Cache-Control": "private, no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def media_response(request: Request, data: bytes, media_type: str) -> Response:
    size = len(data)
    headers = {**PRIVATE, "Accept-Ranges": "bytes"}
    status = 200
    # Ignore unsupported multi-range requests and send the complete representation.
    match = re.fullmatch(r"bytes=([0-9]{0,12})-([0-9]{0,12})", request.headers.get("range", ""))
    if request.method == "GET" and match and any(match.groups()):
        left, right = match.groups()
        if left:
            start, end = int(left), min(int(right or size), size - 1)
        else:
            start, end = max(0, size - int(right)), size - 1
        if start > end:
            headers["Content-Range"] = f"bytes */{size}"
            return Response(status_code=416, headers=headers)
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        data, status = data[start : end + 1], 206
    headers["Content-Length"] = str(len(data))
    return Response(
        b"" if request.method == "HEAD" else data,
        status_code=status,
        media_type=media_type,
        headers=headers,
    )
