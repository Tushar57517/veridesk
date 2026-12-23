import os
from celery import Celery

BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://redis:6379/1")

celery_app = Celery(
    "veridesk",
    broker=BROKER_URL,
    backend=RESULT_BACKEND,
    include=["app.workers.kb_tasks",
             "app.workers.rfp_tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    # Reliability settings: only ack after task finishes, and don't hoard tasks
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    # Keep results for 1 hour so Redis stays lean on 16 GB RAM
    result_expires=3600,
    # Route KB ingestion to its own queue
    task_routes={
        "kb.ingest_document": {"queue": "kb_ingestion"},
    },
)