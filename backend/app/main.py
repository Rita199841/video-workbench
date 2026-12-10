from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Video Workbench API", version="0.1.0")


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: Literal["video-workbench-api"]


@app.get("/api/v1/health", tags=["system"])
def health() -> HealthResponse:
    """Report API liveness."""
    return HealthResponse(status="ok", service="video-workbench-api")
