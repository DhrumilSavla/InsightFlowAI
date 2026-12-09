from celery.exceptions import SoftTimeLimitExceeded

from app.database.connection import SessionLocal
from app.models import Job, JobStatus
from app.services.job_service import run_job
from app.workers.celery_app import celery_app


@celery_app.task(name="insightflow.run_job")
def run_job_task(job_id: str) -> str:
    try:
        run_job(job_id)
    except SoftTimeLimitExceeded:
        db = SessionLocal()
        try:
            job = db.get(Job, job_id)
            if job is not None:
                job.status, job.error = JobStatus.FAILED, "Processing exceeded the time limit."
                db.commit()
        finally:
            db.close()
    return job_id
