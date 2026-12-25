from __future__ import annotations

from celery import Celery

from .config import settings

celery_app = Celery(
    "smart_packing_3d",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.tasks"],
)

celery_app.conf.update(
    task_always_eager=bool(settings.celery_always_eager),
    task_eager_propagates=False,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_acks_late=True,
    broker_connection_retry_on_startup=True,
    task_default_retry_delay=3,
    beat_schedule={
        "cleanup-temp-files-every-30-minutes": {
            "task": "app.tasks.cleanup_temp_files",
            "schedule": 1800.0,
        },
    },
)
