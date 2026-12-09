from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.core.exceptions import NotFoundError
from app.database.connection import get_db
from app.models import Job, User
from app.services.job_service import job_payload

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("/{task_id}/status")
def task_status(task_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    job = db.scalar(select(Job).where(Job.id == task_id, Job.user_id == user.id))
    if job is None:
        raise NotFoundError("Task not found.")
    return job_payload(job)
