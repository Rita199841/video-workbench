"""Bounded streamable HTTP MCP. Never follow links, proxies or redirects."""

import json
import os
import re
import stat
from http.client import HTTPConnection, HTTPSConnection
from ipaddress import ip_address, ip_network
from time import monotonic
from typing import Protocol
from urllib.parse import parse_qsl, urlsplit

from app.core.config import get_settings
from app.daily_config import checked_queries

TOOL = "tiktok_video_search_from_name"
DETAIL = "tiktok_video_request"
POINTS = {TOOL: 2, DETAIL: 1}
MODES = {
    "title": (1, "title"),
    "product": (2, "product_id"),
    "shop": (3, "shop_id"),
    "brand": (4, "brand_name"),
    "creator": (5, "author_id"),
    "tag": (6, "tag_name"),
}
NETWORKS = tuple(
    map(
        ip_network,
        (
            "127.0.0.0/8",
            "10.0.0.0/8",
            "172.16.0.0/12",
            "192.168.0.0/16",
            "::1/128",
            "fc00::/7",
        ),
    )
)
EMPTY = {
    "no data",
    "no results",
    "no data available",
    "no results found",
    "no data found",
    "暂无数据",
    "无数据",
    "未查询到数据",
    "没有找到相关数据",
    "暂无相关数据",
    "没有数据",
}


class SorftimeClient(Protocol):
    def search(self, name: str, site: str, page: int, mode: str = "title") -> list[dict]: ...
    def detail(self, video_id: str, site: str) -> list[dict]: ...


class MockSorftimeClient:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.calls = []

    def search(self, name, site, page, mode="title"):
        self.calls.append((name, site, page, mode))
        if self.error:
            raise self.error
        return self.rows

    def detail(self, video_id, site):
        return self.search(video_id, site, None, "video_ids")


def _credential(cfg):
    if not cfg.sorftime_mcp_url_file:
        return cfg.sorftime_mcp_url.get_secret_value()
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(cfg.sorftime_mcp_url_file, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_size > 8192
        ):
            raise ValueError
        return stream.read(8193).decode().removesuffix("\n").removesuffix("\r")


def _endpoint(value):
    if (
        not value
        or len(value) > 8192
        or not value.isascii()
        or not value.isprintable()
        or " " in value
        or "#" in value
        or "\\" in value
    ):
        raise ValueError
    endpoint = urlsplit(value)
    if endpoint.scheme not in {"http", "https"} or endpoint.username is not None:
        raise ValueError
    host = endpoint.hostname
    if host == "mcp.sorftime.com":
        if (
            endpoint.scheme != "https"
            or endpoint.netloc != host
            or endpoint.path != "/tiktok"
            or not re.fullmatch(r"key=[^&;?]+", endpoint.query)
            or re.search(r"%(?![A-Fa-f0-9]{2})", endpoint.query)
        ):
            raise ValueError
        key = parse_qsl(endpoint.query, strict_parsing=True, errors="strict")[0][1]
        if not key.isprintable() or any(ch.isspace() for ch in key):
            raise ValueError
    else:
        address = ip_address("127.0.0.1" if host == "localhost" else host)
        if not any(address in network for network in NETWORKS) or "%" in host:
            raise ValueError
        host = str(address)
    return endpoint, host


def _rows(payload, depth=0):
    if depth > 10:
        raise ValueError("Invalid MCP structure")
    if isinstance(payload, str):
        text = payload.strip()
        if text.lower().rstrip(".。!\uff01") in EMPTY:
            return []
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        return _rows(json.loads(text), depth + 1)
    if isinstance(payload, list):
        return [row for value in payload for row in _rows(value, depth + 1)]
    if (
        isinstance(payload, dict)
        and not payload.get("error")
        and payload.get("success") is not False
    ):
        if "video_id" in payload or "source_url" in payload or "video_url" in payload:
            row = dict(payload)
            for field, value in payload.items():
                if "_30_day_" in field:
                    key = field.replace("_30_day_", "_30day_")
                    if row.get(key) is None:
                        row[key] = value
            return [row]
        for key in ("data", "records", "result", "items", "videos", "list"):
            if payload.get(key) is not None:
                return _rows(payload[key], depth + 1)
        if "message" in payload:
            return _rows(payload["message"], depth + 1)
    raise ValueError("Invalid MCP result")


def parse_results(result, expected=None):
    if result.get("isError"):
        raise ValueError("MCP tool failed")
    data = result.get("structuredContent")
    if data is None or data == {}:
        data = [
            c["text"] for c in result.get("content", []) if isinstance(c, dict) and c.get("text")
        ]
        if not data:
            raise ValueError("Empty MCP envelope")
    rows = _rows(data)
    if len(rows) > 100 or any(
        not re.fullmatch(r"[0-9]{1,32}", str(r.get("video_id")))
        or (expected and str(r["video_id"]) != expected)
        for r in rows
    ):
        raise ValueError("Invalid video ID or page size")
    return rows


def arguments(tool, schema, query, site, mode=None, page=None):
    props = schema.get("properties", {})
    args = {"site": site}
    if tool == TOOL:
        kind, field = MODES[mode]
        args.update(query_type=kind, page=page)
        args[field if field in props else "name"] = query
    else:
        args["video_id"] = query
    sites = props.get("site", {}).get("enum")
    if sites:
        forms = (site, {"US": "301", "301": "US"}.get(site))
        match = next((value for value in sites if str(value) in forms), None)
        if match is None:
            raise ValueError("Unsupported site")
        args["site"] = match
    if props.get("site", {}).get("type") == "integer":
        args["site"] = int("301" if args["site"] == "US" else args["site"])
    for name in ("query_type", "page", "site"):
        if name in args and props.get(name, {}).get("type") == "string":
            args[name] = str(args[name])
        allowed = props.get(name, {}).get("enum")
        if name in args and allowed and args[name] not in allowed:
            raise ValueError("Unsupported MCP parameter")
    if schema and (
        not set(args) <= props.keys() or not set(schema.get("required", [])) <= args.keys()
    ):
        raise ValueError("Unsupported MCP tool schema")
    return args


def _response(res, rid):
    stream = "text/event-stream" in res.getheader("Content-Type", "")
    left = 4 * 1024 * 1024
    while left > 0:
        raw = res.readline(left + 1) if stream else res.read(left + 1)
        left -= len(raw)
        if not raw or left < 0:
            break
        if stream:
            if not raw.startswith(b"data:"):
                continue
            raw = raw[5:].strip()
        msg = json.loads(raw)
        if msg.get("id") == rid:
            if "error" in msg or not isinstance(msg.get("result"), dict):
                raise ValueError("MCP request failed")
            return msg["result"]
        if not stream:
            break
    raise ValueError("Missing or oversized MCP reply")


class MCPSorftimeClient:
    """Configuration is read only on the server. Construction never opens a socket."""

    def __init__(self):
        cfg = get_settings()
        try:
            endpoint, self.host = _endpoint(_credential(cfg))
            self.port = endpoint.port
            self.connection = HTTPSConnection if endpoint.scheme == "https" else HTTPConnection
            self.path = (endpoint.path or "/") + ("?" + endpoint.query if endpoint.query else "")
            self.headers = {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            }
            auth = cfg.sorftime_mcp_authorization.get_secret_value()
            if auth and self.host != "mcp.sorftime.com":
                if not auth.isprintable():
                    raise ValueError
                self.headers["Authorization"] = auth
        except (ValueError, TypeError, OSError, IndexError):
            raise ValueError(
                "Sorftime 服务地址无效或未配置。请检查服务端配置及 600 文件权限。"
            ) from None
        self.deadline = monotonic() + 75
        self.sequence = 0
        self.catalog = None

    def _rpc(self, method, params, notify=False):
        try:
            return self._send(method, params, notify)
        except Exception:
            raise ValueError("Sorftime 通信失败。请核对积分回执。") from None

    def _send(self, method, params, notify=False):
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError
        conn = self.connection(self.host, self.port, timeout=min(8, remaining))
        data = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            self.sequence += 1
            data["id"] = self.sequence
        try:
            conn.request("POST", self.path, json.dumps(data).encode(), self.headers)
            res = conn.getresponse()
            if res.status not in ((200, 202, 204) if notify else (200,)):
                raise ValueError("MCP gateway unavailable")
            if method == "initialize" and (sid := res.getheader("Mcp-Session-Id")):
                if not sid.isprintable() or len(sid) > 256:
                    raise ValueError("Invalid session")
                self.headers["Mcp-Session-Id"] = sid
            return None if notify else _response(res, self.sequence)
        finally:
            conn.close()

    def _discover(self):
        init = self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "video-workbench", "version": "1.3.0"},
            },
        )
        version = init.get("protocolVersion")
        if version not in {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}:
            raise ValueError("Unsupported MCP protocol")
        self.headers["MCP-Protocol-Version"] = version
        self._rpc("notifications/initialized", {}, True)
        found = {}
        params = {}
        for _ in range(10):
            listing = self._rpc("tools/list", params)
            for tool in listing["tools"]:
                if tool["name"] in POINTS:
                    found[tool["name"]] = tool.get("inputSchema", {})
            if not listing.get("nextCursor") or len(found) == 2:
                break
            params = {"cursor": listing["nextCursor"]}
        return found

    def _call(self, tool, query, site, mode=None, page=None):
        checked_queries(mode or "video_ids", [query])
        try:
            if self.catalog is None:
                self.catalog = self._discover()
            args = arguments(tool, self.catalog[tool], query, site, mode, page)
            result = self._rpc("tools/call", {"name": tool, "arguments": args})
            rows = parse_results(result, query if tool == DETAIL else None)
            # Never persist URLs or arbitrary text echoed by a gateway.
            return [
                {k: v for k, v in r.items() if k not in {"source_url", "video_url", "url"}}
                for r in rows
            ]
        except Exception:
            raise ValueError("Sorftime 工具或响应异常。未自动重试。") from None

    def search(self, name, site, page, mode="title"):
        return self._call(TOOL, name, site, mode, page)

    def detail(self, video_id, site):
        return self._call(DETAIL, video_id, site)
