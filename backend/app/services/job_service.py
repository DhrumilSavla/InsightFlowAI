"""Background job tracking and dispatch.

Jobs are persisted in the `jobs` table so status polling works the same whether work runs in a
Celery worker (CELERY_ENABLED=true, Redis broker) or in-process via FastAPI background tasks.
"""

import logging
import uuid

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.exceptions import AppError
from app.database.connection import SessionLocal
from app.models import Dataset, Job, JobStatus, User

logger = logging.getLogger("insightflow.jobs")

JOB_TYPES = {"ingest", "analytics", "insights", "report"}


def create_job(db: Session, user_id: int, dataset_id: int | None, job_type: str, params: dict | None = None) -> Job:
    assert job_type in JOB_TYPES
    job = Job(id=str(uuid.uuid4()), user_id=user_id, dataset_id=dataset_id, job_type=job_type,
              status=JobStatus.PENDING, params=params or {})
    db.add(job)
    db.commit()
    return job


def dispatch(job: Job, background: BackgroundTasks | None) -> None:
    if settings.CELERY_ENABLED:
        from app.workers.tasks import run_job_task

        run_job_task.delay(job.id)
    elif background is not None:
        background.add_task(run_job, job.id)
    else:
        run_job(job.id)


def run_job(job_id: str) -> None:
    """Execute a job by id with its own DB session. Errors are captured as safe summaries."""
    from app.services import pipeline

    db = SessionLocal()
    try:
        job = db.get(Job, job_id)
        if job is None or job.status not in (JobStatus.PENDING, JobStatus.PROCESSING):
            return
        job.status = JobStatus.PROCESSING
        db.commit()
        dataset = db.get(Dataset, job.dataset_id) if job.dataset_id else None
        user = db.get(User, job.user_id)
        params = job.params or {}
        try:
            if dataset is None or user is None or dataset.user_id != user.id:
                raise AppError("Dataset not found.")
            if job.job_type == "ingest":
                result = pipeline.ingest_dataset(db, dataset)
            elif job.job_type == "analytics":
                a = pipeline.get_analytics(db, dataset, params.get("filters"), refresh=True)
                result = {"kpis": len(a.get("kpis", [])), "charts": len(a.get("charts", [])),
                          "anomalies": a.get("anomalies", {}).get("total_detected", 0)}
            elif job.job_type == "insights":
                ins = pipeline.generate_insights(db, dataset, user, use_llm=params.get("use_llm", True),
                                                 filters=params.get("filters"))
                result = {"generation_id": ins["generation_id"], "source": ins["source"], "items": len(ins["items"])}
            elif job.job_type == "report":
                rep = pipeline.generate_report(db, dataset, user, params.get("report_type", "pdf"), params.get("filters"))
                result = {"report_id": rep.id, "file_name": rep.file_name}
            else:
                raise AppError(f"Unknown job type {job.job_type}")
            job = db.get(Job, job_id)
            job.status, job.result, job.error = JobStatus.COMPLETED, result, None
            db.commit()
        except AppError as exc:
            db.rollback()
            job = db.get(Job, job_id)
            job.status, job.error = JobStatus.FAILED, exc.message
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Job %s (%s) failed", job_id, job.job_type)
            job = db.get(Job, job_id)
            job.status, job.error = JobStatus.FAILED, "Processing failed due to an internal error."
            db.commit()
    finally:
        db.close()


def job_payload(job: Job) -> dict:
    return {"task_id": job.id, "job_type": job.job_type, "status": job.status, "dataset_id": job.dataset_id,
            "result": job.result, "error": job.error, "created_at": job.created_at.isoformat(),
            "updated_at": job.updated_at.isoformat()}
