"""Single public HTTP(S) source, no playlists, cookies, proxies or external downloaders."""

import ipaddress
import json
import socket
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit


def public(address):
    ip = ipaddress.ip_address(address)
    if ip.version == 6:
        if (
            ip.ipv4_mapped
            or ip.sixtofour
            or ip.teredo
            or ip in ipaddress.ip_network("64:ff9b::/96")
        ):
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def validate_url(value: str):
    if (
        not value
        or len(value) > 2083
        or any(c.isspace() or ord(c) < 32 for c in value)
        or "\\" in value
    ):
        raise ValueError("链接格式无效")
    parts = urlsplit(value)
    host = (parts.hostname or "").lower().rstrip(".")
    if (
        parts.scheme not in ("http", "https")
        or not host
        or "@" in parts.netloc
        or "%" in host
        or parts.port not in (None, 443 if parts.scheme == "https" else 80)
        or host.endswith((".localhost", ".local", ".internal", ".home.arpa"))
    ):
        raise ValueError("仅支持公开 HTTP(S) 视频链接")
    try:
        address = socket.inet_ntoa(socket.inet_aton(host))
    except OSError:
        if ":" not in host:
            if "." not in host or all(x.isdigit() for x in host.split(".")):
                raise ValueError("不允许本地地址") from None
            address = None
        else:
            address = host
    if address and not public(address):
        raise ValueError("不允许内部地址")
    path = parts.path
    for _ in range(5):
        if (
            "\\" in path
            or any(ord(c) < 32 for c in path)
            or any(x in {".", ".."} for x in path.split("/"))
        ):
            raise ValueError("非法路径")
        new = unquote(path)
        if path == new:
            return value
        path = new
    raise ValueError("非法路径")


def guard(event, args):
    # Re-check the actual resolved destination on every socket, including redirects.
    if event == "socket.getaddrinfo":
        host = args[0]
        if isinstance(host, bytes):
            host = host.decode("ascii")
        if host:
            validate_url(f"https://[{host}]/" if ":" in host else f"https://{host}/")
    if event == "socket.connect":
        addr = args[1]
        if not isinstance(addr, tuple) or addr[1] not in (80, 443) or not public(addr[0]):
            raise PermissionError("禁止访问内部网络")
    if event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec"):
        raise PermissionError("禁止外部下载器")


def child():
    import resource

    from yt_dlp import YoutubeDL

    url, limit = json.load(sys.stdin)
    validate_url(url)
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    sys.addaudithook(guard)

    def progress(info):
        if max(info.get("downloaded_bytes") or 0, info.get("total_bytes") or 0) > limit:
            raise ValueError("视频过大")

    with YoutubeDL(
        dict(
            format="best[ext=mp4][protocol=https]/best[ext=mp4][protocol=http]",
            outtmpl="source.mp4",
            noplaylist=True,
            playlistend=1,
            max_filesize=limit,
            proxy="",
            enable_file_urls=False,
            cachedir=False,
            quiet=True,
            no_warnings=True,
            fixup="never",
            retries=0,
            socket_timeout=20,
            progress_hooks=[progress],
        )
    ) as ydl:
        if ydl.download([url]):
            raise ValueError("下载未完成")


def download(url, target, limit):
    subprocess.run(
        [sys.executable, "-I", str(Path(__file__).resolve())],
        cwd=target.parent,
        input=json.dumps([validate_url(url), limit]).encode(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=480,
        env={
            "HOME": str(target.parent),
            "PATH": "",
            "YTDLP_NO_PLUGINS": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    )


def inspect_file(file, limit, seconds):
    from app.integrations.media_prep.probe import probe_video
    from app.integrations.tts_analytics.similarity import fingerprint

    state = file.lstat()
    if not stat.S_ISREG(state.st_mode) or state.st_nlink != 1 or not 0 < state.st_size <= limit:
        raise ValueError("文件或大小不符合要求")
    with file.open("rb") as src:
        if src.read(8)[4:] != b"ftyp":
            raise ValueError("不是 MP4")
    p = probe_video(file)
    if p.duration_ms > seconds * 1000 or p.width * p.height > 4096 * 2304:
        raise ValueError("视频时长或分辨率超限")
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-threads",
            "2",
            "-i",
            str(file),
            "-map",
            "0:V:0",
            "-map",
            "0:a:0?",
            "-f",
            "null",
            "-",
        ],
        check=True,
        timeout=300,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    dh = fingerprint(str(file))
    if not dh:
        raise ValueError("无法读取画面")
    return dict(p.model_dump(exclude={"source_path"}), dhash=dh)


if __name__ == "__main__":
    child()


def same_content(store, version, path):
    """Confirm the dHash candidate using decoded video and audio, ignoring container tags."""
    from tempfile import NamedTemporaryFile

    from app.media_response import checked_copy

    def digest(source):
        return subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-protocol_whitelist",
                "file",
                "-f",
                "mov",
                "-i",
                str(source),
                "-map",
                "0:V:0",
                "-map",
                "0:a:0?",
                "-f",
                "hash",
                "-",
            ],
            stderr=subprocess.DEVNULL,
            timeout=120,
        )

    with NamedTemporaryFile(suffix=".mp4") as original:
        checked_copy(store, version.storage_key, version.size_bytes, version.sha256, original)
        original.flush()
        return digest(path) == digest(original.name)
