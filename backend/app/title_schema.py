"""Project title library and candidate exchange types."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Short = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=128, pattern=r"^[^\x00]*$")
]
Line = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=2000, pattern=r"^[^\x00]*$")
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ImportTitles(Input):
    kind: Literal["history", "patterns", "tags", "candidates"]
    content: str = Field(min_length=1, max_length=4 * 1024 * 1024)
    output_version_id: UUID | None = None
    edit_id: Short | None = None
    reference_batch_id: UUID | None = None


class ImportedTitles(BaseModel):
    batch_id: UUID
    imported: int
    skipped: int


class TitleMatch(Input):
    output_version_id: UUID
    product_id: Short


class MatchedTitles(BaseModel):
    added: int


class WriteTitle(Input):
    was_selected: bool = Field(default=False, strict=True)
    output_version_id: UUID
    previous_id: UUID | None = None
    reference_id: UUID | None = None
    title: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=160, pattern=r"^[^\x00]*$"
        ),
    ]
    hook_family: Line = ""
    hashtags: list[Short] = Field(min_length=3, max_length=8)
    note: Line = ""


class TitleDecision(Input):
    action: Literal["select", "unselect", "archive"]
    previous_selected_id: UUID | None
    confirmed_product_id: Short | None = None


class TitleOutput(BaseModel):
    output_version_id: UUID
    line: Literal["A", "B"]
    label: str
    evidence: list[str]


class Resource(BaseModel):
    id: UUID
    batch_id: UUID


class Reference(Resource):
    title_id: str
    title: str
    hook_family: str
    category: str
    views: int | float | None
    ctr: float | None
    gmv: float | None
    orders: int | float | None
    source_video_id: str
    post_date: str
    hashtags: list[str]
    creator: str
    product_id: str
    likes: int | float | None
    comments: int | float | None
    shares: int | float | None
    completion_rate: float | None


class Pattern(Resource):
    pattern_id: str
    hook_family: str
    template: str
    example_title: str
    count: int | float | None
    avg_gmv: float | None
    note: str


class Tag(Resource):
    tag: str
    category_code: str
    note: str


class TitleHistory(BaseModel):
    items: list[Reference]
    total: int


class CandidateView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    output_version_id: UUID
    previous_id: UUID | None
    batch_id: UUID | None
    edit_id: str
    title_id: str
    title: str
    hook_family: str
    hashtags: list[str]
    note: str
    version: int
    source: Literal["manual", "match", "import"]
    status: Literal["active", "selected", "archived", "superseded"]
    reason: str
    evidence: str
    created_at: datetime
    reference: Reference | None = None
    blockers: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    uses: int = 0


class TitleStats(BaseModel):
    history: int
    patterns: int
    tags: int
    pairs: int
    distinct: int


class TitleLibrary(BaseModel):
    outputs: list[TitleOutput]
    products: list[str]
    stats: TitleStats
    candidates: list[CandidateView]
    patterns: list[Pattern]
    tags: list[Tag]
