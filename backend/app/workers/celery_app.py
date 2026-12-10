from celery import Celery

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
    task_default_queue="video-workbench",
    redis_socket_connect_timeout=5,
    redis_socket_timeout=5,
    broker_transport_options={"socket_connect_timeout": 5, "socket_timeout": 5},
)
