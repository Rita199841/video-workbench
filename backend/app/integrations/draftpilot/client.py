"""AScript Web IDE transport, bounded responses and a single execution per job."""

import base64
import json
import math
import re
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from time import monotonic, sleep
from typing import Literal, Protocol
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from .devices import Device

CHUNK = 64 * 1024
MAX_IMAGE = 10 * 1024 * 1024
UNKNOWN = "推送结果未知。请先在手机上核实。禁止自动重试。"


@dataclass(frozen=True)
class Transfer:
    job_id: str
    path: Path
    size: int
    digest: str
    caption: str
    duration: float


@dataclass(frozen=True)
class Result:
    status: Literal["success", "failed", "needs_review"]
    actual_duration: float | None = None
    error: str = ""
    screenshot: bytes | None = None


class DraftPilotClient(Protocol):
    def probe(self) -> bool: ...
    def push(self, job: Transfer) -> Result: ...


class MockDraftPilotClient:
    def __init__(self, result: Result | None = None):
        self.calls = []
        self.result = result or Result("success", 1.0)

    def probe(self):
        return True

    def push(self, job):
        self.calls.append(job.job_id)
        return self.result


def image_type(data: bytes) -> str | None:
    if len(data) > MAX_IMAGE:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    return None


def public_error(value):
    msg = str(value or "手机脚本明确返回失败。")[:500]
    msg = re.sub(r"(?i)(?:https?://|localhost|(?:\d+\.){3}\d+)\S*", "[地址已隐藏]", msg)
    return "".join(c if c.isprintable() else " " for c in msg)


class Rejected(Exception):
    """A definite negative acknowledgement from the device."""


class AScriptDraftPilotClient:
    def __init__(self, device: Device, *, poll_timeout: float = 240, interval: float = 2):
        address = urlsplit(device.base_url)
        self.host = address.hostname
        self.port = address.port
        self.project = device.project
        self.poll_timeout = poll_timeout
        self.interval = interval

    def _call(self, route, params=None, *, form=None, timeout=10, raw=False, limit=1024 * 1024):
        conn = HTTPConnection(self.host, self.port, timeout=timeout)
        if params:
            route += "?" + urlencode(params)
        try:
            if form is None:
                conn.request("GET", route)
            else:
                conn.request(
                    "POST",
                    route,
                    urlencode(form).encode(),
                    {"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
                )
            res = conn.getresponse()
            if not 200 <= res.status < 300:
                if route.startswith("/api/model/run?") and (res.status == 408 or res.status >= 500):
                    # The script may already be running despite a gateway error.
                    raise HTTPException
                raise Rejected("设备拒绝请求。")
            data = res.read(limit + 1)
            if len(data) > limit:
                raise ValueError
            return data if raw else json.loads(data)
        finally:
            conn.close()

    def probe(self):
        try:
            result = self._call("/api/model/get", {"name": self.project}, timeout=3)
            return isinstance(result, dict) and "code" in result
        except (OSError, HTTPException, ValueError, Rejected):
            return False

    def _root(self):
        params = {"name": self.project}
        model = self._call("/api/model/get", params)
        if model.get("code") != 1:
            self._call("/api/model/create", params)
            model = self._call("/api/model/get", params)
        if model.get("code") != 1:
            raise Rejected("手机端项目不可用。")
        path = model["data"]["path"].rstrip("/")
        if not path or not path.isprintable() or ".." in path.split("/") or "\\" in path:
            raise ValueError
        return path

    def _save(self, root, name, payload):
        try:
            self._call(
                "/api/file/create", form={"path": root, "name": name, "type": "file"}, raw=True
            )
        except Rejected:
            # A previously created file can already exist. The save must succeed.
            pass
        value = self._call(
            "/api/file/save", form={"path": root + "/" + name, "content": json.dumps(payload)}
        )
        if value.get("code") != 1:
            raise Rejected("写入手机任务文件失败。")

    def _upload(self, job, remote, name):
        boundary = "----DraftPilot" + uuid4().hex
        head = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="data"; filename="{name}"\r\n'
            "Content-Type: video/mp4\r\n\r\n"
        ).encode()
        tail = f"\r\n--{boundary}--\r\n".encode()
        conn = HTTPConnection(self.host, self.port, timeout=180)
        try:
            conn.putrequest("POST", "/api/file/upload?path=" + quote(remote, safe=""))
            conn.putheader("Content-Type", "multipart/form-data; boundary=" + boundary)
            conn.putheader("Content-Length", str(len(head) + job.size + len(tail)))
            conn.endheaders()
            conn.send(head)
            digest = sha256()
            left = job.size
            with job.path.open("rb") as src:
                while left:
                    buf = src.read(min(left, CHUNK))
                    if not buf:
                        raise Rejected("视频已截断。")
                    digest.update(buf)
                    left -= len(buf)
                    conn.send(buf)
                if src.read(1) or digest.hexdigest() != job.digest:
                    raise Rejected("上传内容与 G3 视频摘要不一致。")
            conn.send(tail)
            res = conn.getresponse()
            if res.status != 200 or json.loads(res.read(65536)).get("code") != 1:
                raise Rejected("视频上传失败。")
        finally:
            conn.close()

    def _screenshot(self, root, path):
        if not isinstance(path, str) or not path:
            return None
        # Only retrieve a file underneath this runner project, never a URL from a result.
        if path.startswith(root + "/"):
            path = path[len(root) + 1 :]
        if not re.fullmatch(r"[\w./ -]{1,384}", path) or any(
            part in ("", ".", "..") for part in path.split("/")
        ):
            return None
        try:
            data = self._call(
                "/api/file/get", {"path": root + "/" + path}, raw=True, limit=MAX_IMAGE
            )
            return data if image_type(data) else None
        except (OSError, HTTPException, ValueError, Rejected):
            return None

    def _poll(self, root, job):
        deadline = monotonic() + self.poll_timeout
        while (left := deadline - monotonic()) > 0:
            try:
                value = self._call(
                    "/api/file/get", {"path": root + "/result.json"}, timeout=min(left, 10)
                )
            except (Rejected, ValueError):
                value = None  # A read can overlap replacement of the JSON file.
            if isinstance(value, dict) and value.get("job_id") == job.job_id:
                duration = value.get("actual_duration")
                if (
                    type(duration) not in (int, float)
                    or not 0 <= duration < 86400
                    or not math.isfinite(duration)
                ):
                    duration = None
                if value.get("status") == "success":
                    return Result("success", duration)
                if value.get("status") == "failed":
                    return Result(
                        "failed",
                        duration,
                        public_error(value.get("error")),
                        self._screenshot(root, value.get("screenshot")),
                    )
            sleep(min(self.interval, max(0, deadline - monotonic())))
        return Result("needs_review", error=UNKNOWN)

    def push(self, job: Transfer) -> Result:
        started = False
        try:
            root = self._root()
            name = "job_" + job.job_id + ".mp4"
            self._upload(job, root + "/" + name, name)
            self._save(
                root,
                "job.json",
                dict(
                    job_id=job.job_id,
                    video_file=name,
                    caption_b64=base64.b64encode(job.caption.encode()).decode(),
                    expected_duration=job.duration,
                ),
            )
            self._save(root, "result.json", dict(job_id=job.job_id, status="pending"))
            self._call("/api/model/stop", raw=True)
            sleep(1)
            started = True
            result = self._call("/api/model/run", {"name": self.project})
            if "code" not in result:
                return Result("needs_review", error=UNKNOWN)
            if result.get("code") != 1:
                raise Rejected("启动草稿脚本失败。")
            return self._poll(root, job)
        except Rejected as exc:
            return Result("failed", error=str(exc))
        except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError):
            if started:
                return Result("needs_review", error=UNKNOWN)
            return Result("failed", error="准备或上传失败。脚本尚未启动。")
