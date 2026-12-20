from uuid import UUID

from celery.signals import worker_ready
from sqlalchemy.orm import Session

from app.assets import storage
from app.auth import engine
from app.harness import (
    media_proxy,
    orchestration_media,
    paid,
    planner,
    render_edits,
    renders,
    storyboard,
    title_rewrite,
    track_a_mix,
    video_analysis,
)
from app.models import PlannerAttempt, now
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
    with Session(engine()) as db:
        for rid in paid.recover(db, PlannerAttempt, now()):
            planner.enqueue(rid)


@celery_app.task(
    name="video_workbench.storyboard.execute",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=160,
    time_limit=180,
)
def generate_storyboard(run_id: str) -> None:
    with Session(engine()) as db:
        storyboard.execute(db, UUID(run_id))


@celery_app.task(name="video_workbench.storyboard.recover", ignore_result=True)
def recover_storyboards() -> None:
    with Session(engine()) as db:
        pending = storyboard.recover(db)
    for rid in pending:
        storyboard.enqueue(rid)


@celery_app.task(
    name="video_workbench.render.execute",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=1500,
    time_limit=1560,
)
def render_storyboard(run_id: str) -> None:
    with Session(engine()) as db:
        renders.execute(db, storage(), UUID(run_id))


@celery_app.task(name="video_workbench.render.recover", ignore_result=True)
def recover_renders() -> None:
    with Session(engine()) as db:
        pending = renders.recover(db)
    for rid in pending:
        renders.enqueue(rid)
    with Session(engine()) as db:
        samples = render_edits.recover(db)
    for eid in samples:
        render_edits.enqueue(eid)


@celery_app.task(
    name="video_workbench.picture.execute",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=480,
    time_limit=520,
)
def edit_picture(edit_id: str) -> None:
    with Session(engine()) as db:
        render_edits.execute(db, storage(), UUID(edit_id))


@celery_app.task(
    name="video_workbench.track_a_mix.execute",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=900,
    time_limit=960,
)
def render_mix(mix_id: str) -> None:
    with Session(engine()) as db:
        track_a_mix.execute(db, storage(), UUID(mix_id))


@celery_app.task(name="video_workbench.track_a_mix.recover", ignore_result=True)
def recover_mixes() -> None:
    with Session(engine()) as db:
        pending = track_a_mix.recover(db)
    for mix_id in pending:
        track_a_mix.enqueue(mix_id)


@celery_app.task(
    name="video_workbench.title_rewrite.execute",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=160,
    time_limit=180,
)
def rewrite_title(run_id: str) -> None:
    with Session(engine()) as db:
        title_rewrite.execute(db, UUID(run_id))


@celery_app.task(name="video_workbench.title_rewrite.recover", ignore_result=True)
def recover_title_rewrites() -> None:
    with Session(engine()) as db:
        pending = title_rewrite.recover(db)
    for rid in pending:
        title_rewrite.dispatch(rid)


@celery_app.task(
    name="video_workbench.media_proxy.execute",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=840,
    time_limit=900,
)
def generate_proxy(project_id: str, version_id: str, ticket: str) -> None:
    with Session(engine()) as db:
        media_proxy.execute(db, storage(), UUID(project_id), UUID(version_id), ticket)


@celery_app.task(
    name="video_workbench.orchestrator.plan",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=100,
    time_limit=120,
)
def plan_project(attempt_id: str) -> None:
    with Session(engine()) as db:
        planner.execute(db, UUID(attempt_id))


@celery_app.task(
    name="video_workbench.orchestrator.scenes",
    ignore_result=True,
    max_retries=0,
    soft_time_limit=840,
    time_limit=900,
)
def inspect_scenes(run_id: str, step_id: str, actor_id: str) -> None:
    with Session(engine()) as db:
        orchestration_media.execute(db, storage(), UUID(run_id), UUID(step_id), UUID(actor_id))


@celery_app.task(name="video_workbench.daily.scan", ignore_result=True)
def daily_scan():
    from app.downloads import expire

    with Session(engine()) as db, db.begin():
        expire(db)
    from app.harness.daily_automation import scan

    with Session(engine()) as db:
        scan(db)


@celery_app.task(
    name="video_workbench.daily.prepare",
    ignore_result=True,
    soft_time_limit=220,
    time_limit=240,
    max_retries=0,
)
def prepare_daily(batch_id: str):
    from app.harness.daily_automation import execute

    with Session(engine()) as db:
        execute(db, storage(), UUID(batch_id))


@celery_app.task(
    name="video_workbench.draftpilot.push",
    ignore_result=True,
    max_retries=0,
    acks_late=False,
    time_limit=1080,
)
def send_draft(key: str):
    from app.harness.draftpilot import execute

    with Session(engine()) as db:
        execute(db, storage(), key)


def _cleanup_drafts():
    from app.harness.draftpilot import recover

    with Session(engine()) as db, db.begin():
        recover(db)


def _draft_timer(sender, **kwargs):
    if any(q.name == "draftpilot_push" for q in sender.task_consumer.queues):
        sender.timer.call_repeatedly(60, _cleanup_drafts)


worker_ready.connect(_draft_timer, weak=False)


@celery_app.task(
    name="video_workbench.research.download", ignore_result=True, max_retries=0, time_limit=1500
)
def download_reference(job_id: str):
    from app.downloads import execute

    with Session(engine()) as db:
        execute(db, storage(), UUID(job_id))
