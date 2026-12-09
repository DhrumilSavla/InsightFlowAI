"""Analytics endpoints. GET endpoints accept an optional `filters` query parameter (JSON list of
{column, op, value}) for dashboard filtering; unfiltered results are cached per data version."""

import json

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, get_owned_dataset
from app.core.exceptions import ValidationFailed
from app.core.rate_limit import rate_limit_user
from app.database.connection import get_db
from app.models import User
from app.schemas.misc import AnalyticsRequest
from app.services import analytics_engine, data_loader, job_service, pipeline

router = APIRouter(prefix="/analytics", tags=["analytics"])


def parse_filters(raw: str | None) -> list[dict] | None:
    if not raw:
        return None
    try:
        val = json.loads(raw)
    except json.JSONDecodeError:
        raise ValidationFailed("filters must be a JSON array.") from None
    if not isinstance(val, list) or len(val) > 20 or not all(isinstance(f, dict) and "column" in f for f in val):
        raise ValidationFailed("filters must be a JSON array of {column, op, value} objects.")
    return val or None


@router.post("/{dataset_id}/generate", dependencies=[rate_limit_user("analytics")])
def generate(dataset_id: int, background: BackgroundTasks, body: AnalyticsRequest | None = None,
             user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    body = body or AnalyticsRequest()
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    filters = [f.model_dump() for f in body.filters] or None
    if body.background:
        job = job_service.create_job(db, user.id, ds.id, "analytics", {"filters": filters})
        job_service.dispatch(job, background)
        return {"task_id": job.id, "status": job.status}
    return pipeline.get_analytics(db, ds, filters, refresh=not filters)


@router.get("/{dataset_id}/summary")
def summary(dataset_id: int, filters: str | None = Query(None), user: User = Depends(get_current_user),
            db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    a = pipeline.get_analytics(db, ds, parse_filters(filters))
    return {k: a.get(k) for k in ("engine_version", "generated_at", "data_version", "filters", "row_count",
                                  "total_row_count", "empty", "dataset_overview", "statistics")} | {
        "kpi_count": len(a.get("kpis", [])), "chart_count": len(a.get("charts", [])),
        "anomaly_summary": {k: a.get("anomalies", {}).get(k) for k in ("total_detected", "by_severity", "disclaimer")},
    }


@router.get("/{dataset_id}/kpis")
def kpis(dataset_id: int, filters: str | None = Query(None), user: User = Depends(get_current_user),
         db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    a = pipeline.get_analytics(db, ds, parse_filters(filters))
    return {"kpis": a.get("kpis", []), "row_count": a.get("row_count"), "filters": a.get("filters")}


@router.get("/{dataset_id}/charts")
def charts(dataset_id: int, filters: str | None = Query(None), user: User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    a = pipeline.get_analytics(db, ds, parse_filters(filters))
    return {"charts": a.get("charts", []), "row_count": a.get("row_count"), "filters": a.get("filters")}


@router.get("/{dataset_id}/anomalies")
def anomalies(dataset_id: int, filters: str | None = Query(None), user: User = Depends(get_current_user),
              db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    return pipeline.get_analytics(db, ds, parse_filters(filters)).get("anomalies", {})


@router.get("/{dataset_id}/full")
def full(dataset_id: int, filters: str | None = Query(None), user: User = Depends(get_current_user),
         db: Session = Depends(get_db)):
    """Everything the dashboard needs in one call."""
    ds = get_owned_dataset(dataset_id, user, db)
    return pipeline.get_analytics(db, ds, parse_filters(filters))


@router.get("/{dataset_id}/filters")
def filter_options(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    return {"filters": analytics_engine.filter_options(data_loader.load_dataset_frame(ds), ds.profile)}
