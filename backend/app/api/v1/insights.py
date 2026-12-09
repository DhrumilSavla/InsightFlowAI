from fastapi import APIRouter, BackgroundTasks, Depends
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, get_owned_dataset
from app.core.rate_limit import rate_limit_user
from app.database.connection import get_db
from app.models import User
from app.schemas.misc import InsightRequest
from app.services import job_service, pipeline

router = APIRouter(prefix="/insights", tags=["insights"])


@router.post("/{dataset_id}/generate", dependencies=[rate_limit_user("insights", 10)])
def generate(dataset_id: int, background: BackgroundTasks, body: InsightRequest | None = None,
             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Generate insights. An external LLM is used only if configured AND the user has consented
    (PATCH /users/me {"llm_consent": true}); otherwise rule-based insights are produced."""
    body = body or InsightRequest()
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    filters = [f.model_dump() for f in body.filters] or None
    if body.background:
        job = job_service.create_job(db, user.id, ds.id, "insights", {"filters": filters, "use_llm": body.use_llm})
        job_service.dispatch(job, background)
        return {"task_id": job.id, "status": job.status}
    return pipeline.generate_insights(db, ds, user, use_llm=body.use_llm, filters=filters)


@router.get("/{dataset_id}")
def get_insights(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    return pipeline.insights_payload(pipeline.latest_insights(db, ds.id))
