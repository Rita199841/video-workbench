from app.workers.celery_app import celery_app


@celery_app.task(name="video_workbench.smoke.echo")
def echo(value: str) -> str:
    return value
