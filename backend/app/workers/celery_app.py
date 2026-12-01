from celery import Celery
from backend.app.core.config import get_settings

settings = get_settings()

celery_app = Celery(
    "voice_outreach",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["backend.app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    beat_schedule={
        "dispatch-due-campaigns-every-30s": {
            "task": "backend.app.workers.tasks.tick_running_campaigns",
            "schedule": 30.0,
        }
    },
)
