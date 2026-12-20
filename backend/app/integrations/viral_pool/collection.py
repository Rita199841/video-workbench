"""Share the same call plan and normalization across manual and scheduled runs."""

from datetime import UTC, date, datetime
from uuid import uuid4

from app.daily_config import PoolPolicy, checked_queries
from app.integrations.viral_pool.client import DETAIL, POINTS, TOOL, SorftimeClient
from app.integrations.viral_pool.scoring import normalize_and_score


def estimate(mode, queries, pages):
    calls = len(queries) * (1 if mode == "video_ids" else pages)
    return calls, calls * POINTS[DETAIL if mode == "video_ids" else TOOL]


def collect(
    service: SorftimeClient,
    mode: str,
    queries: list[str],
    site: str,
    pages: int,
    day: date,
    policy: PoolPolicy,
):
    data = []
    matches: dict[str, list[str]] = {}
    batch = uuid4().hex
    for query in checked_queries(mode, queries):
        for page in range(1, (1 if mode == "video_ids" else pages) + 1):
            rows = (
                service.detail(query, site)
                if mode == "video_ids"
                else service.search(query, site, page, mode)
            )
            stamp = datetime.now(UTC).isoformat()
            for row in rows:
                data.append(dict(row, observed_at=stamp))
                terms = matches.setdefault(str(row.get("video_id")), [])
                if query not in terms:
                    terms.append(query)
    scored = normalize_and_score(data, day, policy)
    for row in scored:
        row.update(
            source="sorftime",
            site=site,
            mode=mode,
            search_terms=matches[row["video_id"]],
            evidence_id=f"sf:{batch}:{row['video_id']}",
        )
    return len(data), scored
