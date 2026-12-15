from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import assets, auth, projects
from app.core.config import get_settings
from app.research import router as research_router

app = FastAPI(title="Video Workbench API", version="0.1.0")

if origin := get_settings().web_origin:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin],
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

for api in (auth.router, projects.router, projects.cost_reviews, assets.router):
    app.include_router(api, prefix="/api/v1")

app.include_router(research_router, prefix="/api/v1")


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: Literal["video-workbench-api"]


@app.get("/api/v1/health", tags=["system"])
def health() -> HealthResponse:
    """Report API liveness."""
    return HealthResponse(status="ok", service="video-workbench-api")
