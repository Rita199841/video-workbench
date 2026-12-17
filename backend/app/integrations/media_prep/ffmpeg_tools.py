"""Cross-platform FFmpeg / FFprobe resolution and subprocess execution."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

_COMMON_BIN_DIRS = (
    Path("/opt/homebrew/bin"),
    Path("/usr/local/bin"),
)


class FFmpegNotFoundError(FileNotFoundError):
    """Raised when ffmpeg or ffprobe cannot be located."""


class FFmpegExecutionError(RuntimeError):
    """Raised when an ffmpeg/ffprobe command fails."""


def find_binary(name: str, env_keys: tuple[str, ...]) -> str:
    """Locate ffmpeg/ffprobe via env override, PATH, or known local toolchain directories."""
    for key in env_keys:
        override = os.environ.get(key)
        if override and Path(override).is_file():
            return override

    exe = f"{name}.exe" if os.name == "nt" else name
    found = shutil.which(exe) or shutil.which(name)
    if found:
        return found

    for directory in _COMMON_BIN_DIRS:
        candidate = directory / exe
        if candidate.is_file():
            return str(candidate)

    raise FFmpegNotFoundError(
        f"找不到 `{name}` 可执行文件。请将其加入 PATH 或设置环境变量 {env_keys[0]}。"
    )


def find_ffmpeg() -> str:
    return find_binary("ffmpeg", ("WORKBENCH_FFMPEG_BIN", "FFMPEG_BIN"))


def find_ffprobe() -> str:
    return find_binary("ffprobe", ("WORKBENCH_FFPROBE_BIN", "FFPROBE_BIN"))


def run_command(
    cmd: list[str],
    *,
    timeout: float = 300.0,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run an ffmpeg/ffprobe command safely with captured UTF-8 output."""
    try:
        proc = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise FFmpegNotFoundError(f"无法执行命令:{cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise FFmpegExecutionError(f"媒体处理超时(>{timeout}s):{' '.join(cmd[:6])}") from exc

    if check and proc.returncode != 0:
        stderr_tail = "\n".join(proc.stderr.strip().splitlines()[-12:])
        raise FFmpegExecutionError(
            f"命令退出码 {proc.returncode}: {' '.join(cmd[:6])}\n{stderr_tail}"
        )
    return proc
