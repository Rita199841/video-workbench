"""Advisory local frame comparison. Never infers rights or rejects an upload."""

import subprocess


def fingerprint(path: str) -> str | None:
    try:
        frame = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-f",
                "mov",
                "-threads",
                "1",
                "-i",
                path,
                "-map",
                "0:V:0",
                "-frames:v",
                "1",
                "-vf",
                "scale=9:8,format=gray",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "pipe:1",
            ],
            timeout=8,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    if not isinstance(frame, bytes) or len(frame) != 72:
        return None
    bits = 0
    for i in range(72):
        if i % 9:
            bits = (bits << 1) | (frame[i - 1] > frame[i])
    return f"{bits:016x}"


def mark_similar(assets):
    # Caller supplies just one authorized project. Compare each distinct pair once.
    previous = []
    for asset in assets:
        if asset.dhash is None:
            continue
        value = int(asset.dhash, 16)
        for other, code in previous:
            if asset.id != other.id and (value ^ code).bit_count() <= 8:
                asset.similar_asset_ids.append(other.id)
                other.similar_asset_ids.append(asset.id)
        previous.append((asset, value))
    return assets
