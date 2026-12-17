"""Short background dispatch after commit. Local scene inspection never creates stock."""

import logging
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets
from app.auth import engine, log_event
from app.harness import media_proxy, paid
from app.integrations.media_prep import detect_shots, probe_video
from app.integrations.storage import StorageAdapter
from app.media_response import checked_copy
from app.models import Member, OrchestratorRun, OrchestratorStep, now

logger = logging.getLogger(__name__)


def send_proxy(pid: UUID, vid: UUID, ticket: str):
    with Session(engine()) as db:
        try:
            media_proxy.dispatch(db, pid, vid, ticket)
        except HTTPException:
            # dispatch recorded the broker failure. The next advance observes that ticket.
            logger.warning("Proxy dispatch failed for version %s", vid)


def send_scene(run_id: UUID, step_id: UUID, actor: UUID):
    from app.workers.tasks import inspect_scenes

    try:
        inspect_scenes.apply_async(args=[str(run_id), str(step_id), str(actor)], retry=False)
    except Exception:
        logger.warning("Scene dispatch failed for step %s", step_id)
        with Session(engine()) as db, db.begin():
            _finish(db, run_id, step_id, actor, None, "queued")


def _locked(db, run_id, step_id, status):
    run = db.get(OrchestratorRun, run_id, with_for_update=True, populate_existing=True)
    if not run or run.status != "running":
        return None
    step = db.scalar(
        select(OrchestratorStep)
        .filter_by(id=step_id, run_id=run.id, step_key="scene_detect", status=status)
        .execution_options(populate_existing=True)
    )
    if not step:
        return None
    return run, step


def _finish(db, run_id, step_id, actor, shots, status):
    pair = _locked(db, run_id, step_id, status)
    if not pair:
        return
    run, step = pair
    if run.context_json.get("scene_actor") != str(actor):
        return
    if shots is None:
        run.status = step.status = "failed"
        step.error_message = "本地切镜失败。请检查授权、原片及转码队列。"
    else:
        paid.lock_editor(db, run.project_id, actor)
        run.context_json = {**run.context_json, "scenes": shots}
        step.status = "completed"
        step.output_ref = "context:scenes"
        step.cost_cents = 0
    run.updated_at = now()
    log_event(
        db,
        Member(project_id=run.project_id, user_id=actor),
        "orchestrator.step_executed",
        run.id,
        step=step.step_key,
        status=step.status,
    )


def execute(db: Session, store: StorageAdapter, run_id: UUID, step_id: UUID, actor: UUID):
    try:
        with db.begin():
            pair = _locked(db, run_id, step_id, "queued")
            if not pair:
                return
            run, step = pair
            if run.context_json.get("scene_actor") != str(actor):
                return
            paid.lock_editor(db, run.project_id, actor)
            asset, version = assets.preview_version(db, UUID(step.input_ref))
            if (
                asset.project_id != run.project_id
                or version.sha256 != run.context_json["source"]["asset_sha256"]
            ):
                raise ValueError("Version changed")
            original = version.storage_key, version.size_bytes, version.sha256
            step.status = "running"
        with TemporaryDirectory(prefix="workbench-scenes-") as directory:
            path = Path(directory) / "source.mp4"
            with path.open("wb") as target:
                checked_copy(store, *original, target)
            shots = detect_shots(probe_video(path), source_id="local")
            if not shots or len(shots) > 2000:
                raise ValueError("Unsupported number of shots")
            rows = [
                s.model_dump(include={"start_ms", "end_ms", "is_black_filtered", "shot_index"})
                for s in shots
            ]
        with db.begin():
            _finish(db, run_id, step_id, actor, rows, "running")
    except Exception:
        db.rollback()
        with db.begin():
            for state in ("running", "queued"):
                _finish(db, run_id, step_id, actor, None, state)
        raise RuntimeError("Scene inspection failed") from None
