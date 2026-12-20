"""Validated project settings shared by analytics and manual collection."""

from typing import Annotated, Self

from pydantic import Field, StringConstraints, field_validator, model_validator

from app.daily_config import Market, Query, StrictModel, checked_queries


class WatchedCreator(StrictModel):
    handle: Query
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None

    @field_validator("handle")
    @classmethod
    def clean_handle(cls, value: str) -> str:
        handle = value.removeprefix("@").strip()
        if not handle or "@" in handle:
            raise ValueError("请填写有效的达人账号。")
        checked_queries("creator", [handle])
        return handle

    @field_validator("note")
    @classmethod
    def clean_note(cls, value: str | None) -> str | None:
        if value and not value.isprintable():
            raise ValueError("备注中不能包含控制字符。")
        return value or None


class Watchlist(StrictModel):
    site: Market = "US"
    categories: list[Query] = Field(default_factory=list, max_length=20)
    creators: list[WatchedCreator] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def check(self) -> Self:
        checked_queries("title", self.categories)
        if len({k.casefold() for k in self.categories}) != len(self.categories):
            raise ValueError("监控品类词不可重复。")
        if len({c.handle.casefold() for c in self.creators}) != len(self.creators):
            raise ValueError("监控达人不可重复。")
        return self


class WatchlistUpdate(Watchlist):
    # Interactive clients send the last seen value so two open tabs cannot lose edits.
    previous: Watchlist | None = None
