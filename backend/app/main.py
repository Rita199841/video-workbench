from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import (
    assets,
    auth,
    daily_automation,
    downloads,
    library,
    operations,
    orchestrator,
    projects,
    publishing,
    titles,
)
from app.agent import router as agent_router
from app.asset_access import router as asset_access_router
from app.core.config import get_settings
from app.cost_report import router as report_router
from app.harness import mix_batch
from app.harness.media_proxy import router as media_proxy_router
from app.harness.registry import router as registry_router
from app.harness.render_audio import router as render_audio_router
from app.harness.render_edits import router as render_edits_router
from app.harness.render_reviews import router as render_review_router
from app.harness.renders import router as render_router
from app.harness.storyboard import router as storyboard_router
from app.harness.title_rewrite import router as rewrite_router
from app.harness.track_a import router as track_a_router
from app.harness.track_a_mix import router as track_a_mix_router
from app.harness.track_a_review import router as track_a_review_router
from app.harness.track_b import router as track_b_router
from app.harness.video_analysis import router as analysis_router
from app.integrations.media_signing import protect_access_log
from app.publish_schedule import router as schedule_router
from app.research import router as research_router
from app.sorftime import router as sorftime_router
from app.tts_analytics import router as tts_router

protect_access_log()
app = FastAPI(title="Video Workbench API", version="0.1.0")

if origin := get_settings().web_origin:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin],
        allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "Range"],
        expose_headers=["Accept-Ranges", "Content-Range"],
    )

for api in (
    operations.router,
    downloads.router,
    library.router,
    auth.router,
    projects.router,
    projects.cost_reviews,
    assets.router,
    titles.router,
):
    app.include_router(api, prefix="/api/v1")

app.include_router(agent_router, prefix="/api/v1")
app.include_router(report_router, prefix="/api/v1")
app.include_router(media_proxy_router, prefix="/api/v1")
app.include_router(registry_router, prefix="/api/v1")
app.include_router(daily_automation.router, prefix="/api/v1")
app.include_router(orchestrator.router, prefix="/api/v1")
app.include_router(publishing.router, prefix="/api/v1")
app.include_router(schedule_router, prefix="/api/v1")
app.include_router(rewrite_router, prefix="/api/v1")
app.include_router(research_router, prefix="/api/v1")
app.include_router(sorftime_router, prefix="/api/v1")
app.include_router(tts_router, prefix="/api/v1")
app.include_router(track_b_router, prefix="/api/v1")
app.include_router(mix_batch.router, prefix="/api/v1")
app.include_router(track_a_router, prefix="/api/v1")
app.include_router(track_a_mix_router, prefix="/api/v1")
app.include_router(track_a_review_router, prefix="/api/v1")
app.include_router(asset_access_router, prefix="/api/v1")
app.include_router(analysis_router, prefix="/api/v1")
app.include_router(storyboard_router, prefix="/api/v1")
app.include_router(render_router, prefix="/api/v1")
app.include_router(render_audio_router, prefix="/api/v1")
app.include_router(render_review_router, prefix="/api/v1")
app.include_router(render_edits_router, prefix="/api/v1")


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: Literal["video-workbench-api"]


@app.get("/api/v1/health", tags=["system"])
def health() -> HealthResponse:
    """Report API liveness."""
    return HealthResponse(status="ok", service="video-workbench-api")
