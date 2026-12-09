"""Celery application (Redis broker/backend). Start a worker with:

    celery -A app.workers.celery_app worker --loglevel=info
"""

from celery import Celery

from app.core.config import settings

celery_app = Celery("insightflow", broker=settings.REDIS_URL, backend=settings.REDIS_URL, include=["app.workers.tasks"])
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    task_soft_time_limit=settings.PROCESSING_TIMEOUT_SECONDS,
    task_time_limit=settings.PROCESSING_TIMEOUT_SECONDS + 30,
    worker_max_tasks_per_child=50,  # bound memory growth from large pandas workloads
    broker_connection_retry_on_startup=True,
)
