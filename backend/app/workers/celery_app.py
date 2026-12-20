from celery import Celery
from kombu import Queue

from app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "video_workbench",
    broker=settings.redis_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    result_expires=300,
    task_create_missing_queues=False,
    task_queues=tuple(
        Queue(q, routing_key=q)
        for q in ("video-workbench", "track_a_mix", "hypit_render", "draftpilot_push")
    ),
    task_routes={
        "video_workbench.research.download": {"queue": "track_a_mix"},
        "video_workbench.draftpilot.push": {"queue": "draftpilot_push"},
        "video_workbench.daily.scan": {"queue": "video-workbench"},
        "video_workbench.daily.prepare": {"queue": "video-workbench"},
        "video_workbench.picture.execute": {"queue": "track_a_mix"},
        "video_workbench.orchestrator.scenes": {"queue": "track_a_mix"},
        "video_workbench.orchestrator.plan": {"queue": "video-workbench"},
        "video_workbench.media_proxy.execute": {"queue": "track_a_mix"},
        "video_workbench.track_a_mix.execute": {"queue": "track_a_mix"},
        "video_workbench.render.execute": {"queue": "hypit_render"},
    },
    worker_prefetch_multiplier=1,
    task_default_queue="video-workbench",
    beat_schedule={
        "daily-preparation": {"task": "video_workbench.daily.scan", "schedule": 60.0},
        "recover-track-a-mixes": {
            "task": "video_workbench.track_a_mix.recover",
            "schedule": 60.0,
        },
        "recover-renders": {
            "task": "video_workbench.render.recover",
            "schedule": 60.0,
        },
        "recover-video-analysis": {
            "task": "video_workbench.video_analysis.recover",
            "schedule": 60.0,
        },
        "recover-title-rewrites": {
            "task": "video_workbench.title_rewrite.recover",
            "schedule": 60.0,
        },
        "recover-storyboards": {
            "task": "video_workbench.storyboard.recover",
            "schedule": 60.0,
        },
    },
    redis_socket_connect_timeout=5,
    redis_socket_timeout=5,
    broker_transport_options={"socket_connect_timeout": 5, "socket_timeout": 5},
)
