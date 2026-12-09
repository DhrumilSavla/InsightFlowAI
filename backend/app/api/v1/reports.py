"""Reports. Note the two id kinds, kept from the documented API surface:
POST /reports/{dataset_id}/generate and GET /reports/{dataset_id} take a *dataset* id;
GET /reports/{report_id}/download and DELETE /reports/file/{report_id} take a *report* id."""

from fastapi import APIRouter, BackgroundTasks, Depends, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.dependencies import get_current_user, get_owned_dataset, get_owned_report
from app.core.exceptions import NotFoundError
from app.core.rate_limit import rate_limit_user
from app.database.connection import get_db
from app.models import Report, User
from app.schemas.misc import ReportOut, ReportRequest
from app.services import file_service, job_service, pipeline

router = APIRouter(prefix="/reports", tags=["reports"])

MEDIA = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "csv": "text/csv", "cleaned_csv": "text/csv"}


@router.post("/{dataset_id}/generate", dependencies=[rate_limit_user("reports", 10)])
def generate(dataset_id: int, background: BackgroundTasks, body: ReportRequest | None = None,
             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    body = body or ReportRequest()
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    filters = [f.model_dump() for f in body.filters] or None
    if body.background:
        job = job_service.create_job(db, user.id, ds.id, "report", {"report_type": body.report_type, "filters": filters})
        job_service.dispatch(job, background)
        return {"task_id": job.id, "status": job.status}
    report = pipeline.generate_report(db, ds, user, body.report_type, filters)
    return ReportOut.model_validate(report)


@router.get("/{dataset_id}", response_model=list[ReportOut])
def list_reports(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    return list(db.scalars(select(Report).where(Report.dataset_id == ds.id, Report.user_id == user.id)
                           .order_by(Report.generated_at.desc(), Report.id.desc())))


@router.get("/{report_id}/download")
def download(report_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    report = get_owned_report(report_id, user, db)
    path = file_service.report_path(report.file_path)
    if not path.is_file():
        raise NotFoundError("The report file is no longer available. Please regenerate it.")
    return FileResponse(path, media_type=MEDIA.get(report.report_type, "application/octet-stream"),
                        filename=report.file_name, headers={"Cache-Control": "no-store"})


@router.delete("/file/{report_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_report(report_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    report = get_owned_report(report_id, user, db)
    rel = report.file_path
    db.delete(report)
    db.commit()
    file_service.delete_quietly(settings.REPORT_DIR, rel)
