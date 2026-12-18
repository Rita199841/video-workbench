"""Bounded streamable HTTP MCP. Never follow links, proxies or redirects."""

import json
from http.client import HTTPConnection, HTTPSConnection
from ipaddress import ip_address, ip_network
from time import monotonic
from typing import Protocol
from urllib.parse import urlsplit

from app.core.config import get_settings

TOOL = "tiktok_video_search_from_name"
NETWORKS = tuple(
    map(
        ip_network,
        ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7"),
    )
)


class SorftimeClient(Protocol):
    def search(self, name: str, site: str, page: int) -> list[dict]: ...


class MockSorftimeClient:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.calls = []

    def search(self, name, site, page):
        self.calls.append((name, site, page))
        if self.error:
            raise self.error
        return self.rows


def parse_results(result):
    if result.get("isError"):
        raise ValueError("MCP tool failed")
    candidates = [result.get("structuredContent")]
    candidates.extend(c.get("text") for c in result.get("content", []) if isinstance(c, dict))
    for obj in candidates:
        for _ in range(5):
            if isinstance(obj, list):
                rows = [r for r in obj[:100] if isinstance(r, dict)]
                if obj and not rows:
                    break
                return rows
            if isinstance(obj, str):
                try:
                    obj = json.loads(obj)
                except ValueError:
                    break
            elif isinstance(obj, dict):
                obj = next(
                    (obj[k] for k in ("data", "records", "result", "items") if k in obj), None
                )
            else:
                break
    raise ValueError("Unrecognized MCP payload")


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
    """Only a preconfigured local/private MCP gateway. No dynamic host input."""

    def __init__(self):
        cfg = get_settings()
        endpoint = urlsplit(cfg.sorftime_mcp_url.get_secret_value())
        if (
            endpoint.scheme not in {"http", "https"}
            or endpoint.username is not None
            or endpoint.fragment
        ):
            raise ValueError("Private MCP gateway required")
        host = endpoint.hostname
        address = ip_address("127.0.0.1" if host == "localhost" else host)
        if not any(address in network for network in NETWORKS):
            raise ValueError("Public MCP endpoint disabled")
        self.host = str(address)
        self.port = endpoint.port
        self.connection = HTTPSConnection if endpoint.scheme == "https" else HTTPConnection
        self.path = (endpoint.path or "/") + ("?" + endpoint.query if endpoint.query else "")
        self.headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        auth = cfg.sorftime_mcp_authorization.get_secret_value()
        if auth:
            if "\r" in auth or "\n" in auth:
                raise ValueError("Invalid authorization")
            self.headers["Authorization"] = auth
        self.deadline = monotonic() + 75
        self.sequence = 0

    def _rpc(self, method, params, notify=False):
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

    def search(self, name, site, page):
        if not self.sequence:
            init = self._rpc(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "video-workbench", "version": "1.1.0"},
                },
            )
            version = init.get("protocolVersion")
            if version not in {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}:
                raise ValueError("Unsupported MCP protocol")
            self.headers["MCP-Protocol-Version"] = version
            self._rpc("notifications/initialized", {}, True)
            if TOOL not in {t["name"] for t in self._rpc("tools/list", {})["tools"]}:
                raise ValueError("Missing MCP search tool")
        result = self._rpc(
            "tools/call",
            {
                "name": TOOL,
                "arguments": {"name": name, "site": site, "page": page, "query_type": 1},
            },
        )
        return parse_results(result)
