import re
from ipaddress import IPv4Address, IPv4Network

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from app.core.config import get_settings

NETWORKS = tuple(map(IPv4Network, ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
KEY = r"^[a-zA-Z0-9_-]{1,40}$"


class Device(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)
    key: str = Field(pattern=KEY)
    label: str = Field(min_length=1, max_length=64)
    base_url: str = Field(repr=False, exclude=True)
    project: str = Field(default="DraftPilotRunner", pattern=r"^[\w-]{1,64}$")

    account_handle: str | None = Field(default=None, pattern=r"^@?[a-zA-Z0-9_.-]{1,64}$")
    channel_name: str | None = Field(default=None, min_length=1, max_length=64)
    platform: str | None = Field(default=None, min_length=1, max_length=32)

    def matches(self, plan):
        snapshot = plan.snapshot
        if snapshot.get("device_key"):
            if (
                snapshot["device_key"] != self.key
                or self.platform != snapshot.get("platform")
                or not self.account_handle
            ):
                return False
        return (
            not self.account_handle
            or self.account_handle.removeprefix("@").lower() == plan.account_key
        )

    @field_validator("label", "account_handle", "channel_name", "platform")
    @classmethod
    def label_only(cls, s):
        if s is None:
            return None
        if (
            not s.strip()
            or not s.isprintable()
            or re.search(r"://|(?:\d+\.){3}\d+|localhost", s, re.I)
        ):
            raise ValueError("设备标签不能含地址")
        return s.strip()

    @field_validator("base_url")
    @classmethod
    def private(cls, value):
        m = re.fullmatch(r"http://(localhost|[0-9.]+)(?::([0-9]{1,5}))?/?", value)
        if not m:
            raise ValueError("必须为局域网 HTTP 地址")
        host = IPv4Address("127.0.0.1" if m[1] == "localhost" else m[1])
        port = int(m[2] or "80")
        if not 1 <= port <= 65535 or not any(host in network for network in NETWORKS):
            raise ValueError("设备不在允许的网络")
        return f"http://{host}:{port}"


def devices(*, readonly: bool = False) -> dict[str, Device]:
    try:
        settings = get_settings()
        source = settings.draftpilot_probe_slots_json if readonly else None
        slots = TypeAdapter(list[Device]).validate_json(
            (source or settings.draftpilot_devices_json).get_secret_value()
        )
        table = {d.key: d for d in slots}
        if len(table) != len(slots) or len({d.base_url for d in slots}) != len(slots):
            raise ValueError
        return table
    except ValueError:
        raise ValueError("设备配置无效或存在重复槽位。") from None
