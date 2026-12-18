"""Caption centers in the logical portrait canvas, independent of export resolution."""

from pydantic import BaseModel, ConfigDict, Field


class CaptionStyle(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    x: int = Field(ge=36, le=684)
    y: int = Field(ge=64, le=1216)
    font_size: int = Field(ge=24, le=88)
