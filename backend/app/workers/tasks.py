from uuid import UUID

from sqlalchemy.orm import Session

from app.assets import storage
from app.auth import engine
from app.harness import video_analysis
from app.workers.celery_app import celery_app


@celery_app.task(name="video_workbench.smoke.echo")
def echo(value: str) -> str:
    return value


@celery_app.task(
    name="video_workbench.video_analysis.execute",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=160,
    time_limit=180,
)
def analyze_video(run_id: str) -> None:
    with Session(engine()) as db:
        video_analysis.execute(db, storage(), UUID(run_id))


@celery_app.task(name="video_workbench.video_analysis.recover", ignore_result=True)
def recover_analyses() -> None:
    with Session(engine()) as db:
        pending = video_analysis.recover(db)
    for rid in pending:
        video_analysis.enqueue(rid)
