"""Processing steps shared by API handlers and background workers.

Each step loads what it needs from the database with its own session, so it can run in a Celery
worker, a FastAPI background task, or inline.
"""

import logging
import uuid

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.ai.llm_provider import llm_available_for
from app.core.config import settings
from app.core.exceptions import AppError, ValidationFailed
from app.models import Dataset, DatasetColumn, Insight, ProcessingStatus, Report, User
from app.services import analytics_engine, data_loader, data_profiler, file_service, insight_engine, report_engine

logger = logging.getLogger("insightflow.pipeline")


# ----------------------------------------------------------------------------- ingestion

def ingest_dataset(db: Session, dataset: Dataset) -> dict:
    """Parse the original upload (selected sheet), store a typed parquet copy and profile it."""
    dataset.processing_status = ProcessingStatus.PROCESSING
    dataset.error_message = None
    db.commit()
    try:
        df, meta = data_loader.parse_upload(dataset.storage_path, dataset.file_type, dataset.selected_sheet,
                                            dataset.encoding, dataset.delimiter)
        rel, path = file_service.derived_path(dataset.user_id, ".parquet")
        data_loader.write_parquet(df, path)
        old_parsed, old_clean = dataset.parsed_path, dataset.cleaned_path
        dataset.parsed_path = rel
        dataset.cleaned_path = None  # a re-parse (e.g. new sheet) invalidates any cleaned copy
        dataset.encoding = meta.get("encoding", dataset.encoding)
        dataset.delimiter = meta.get("delimiter", dataset.delimiter)
        if meta.get("sheet"):
            dataset.selected_sheet = meta["sheet"]
        set_profile(db, dataset, data_profiler.profile_dataframe(df))
        dataset.processing_status = ProcessingStatus.READY
        db.commit()
        for old in (old_parsed, old_clean):
            if old and old != rel:
                file_service.delete_quietly(settings.UPLOAD_DIR, old)
        return {"dataset_id": dataset.id, "row_count": dataset.row_count, "column_count": dataset.column_count}
    except AppError as exc:
        db.rollback()
        dataset.processing_status = ProcessingStatus.FAILED
        dataset.error_message = exc.message
        db.commit()
        raise
    except Exception:
        db.rollback()
        logger.exception("Ingestion failed for dataset %s", dataset.id)
        dataset.processing_status = ProcessingStatus.FAILED
        dataset.error_message = "The file could not be processed. Check that it is a valid, non-empty table."
        db.commit()
        raise


def set_profile(db: Session, dataset: Dataset, profile: dict) -> None:
    dataset.profile = profile
    dataset.analytics = None
    dataset.data_version = (dataset.data_version or 0) + 1
    dataset.row_count = profile["row_count"]
    dataset.column_count = profile["column_count"]
    db.execute(delete(DatasetColumn).where(DatasetColumn.dataset_id == dataset.id))
    for i, c in enumerate(profile["columns"]):
        db.add(DatasetColumn(dataset_id=dataset.id, position=i, column_name=c["name"], detected_type=c["detected_type"],
                             missing_count=c["missing_count"], unique_count=c["unique_count"]))


def require_ready(dataset: Dataset) -> None:
    if dataset.processing_status != ProcessingStatus.READY or not dataset.profile:
        msg = {
            ProcessingStatus.AWAITING_SHEET: "Select a worksheet before analysing this workbook.",
            ProcessingStatus.PROCESSING: "The dataset is still being processed.",
            ProcessingStatus.FAILED: f"Dataset processing failed: {dataset.error_message or 'unknown error'}",
        }.get(dataset.processing_status, "The dataset is not ready yet.")
        raise ValidationFailed(msg, code="dataset_not_ready")


# ----------------------------------------------------------------------------- analytics

def get_analytics(db: Session, dataset: Dataset, filters: list[dict] | None = None, *, refresh: bool = False) -> dict:
    """Cached unfiltered analytics for the current data version; filtered results are computed on demand."""
    require_ready(dataset)
    cached = dataset.analytics
    if not filters and not refresh and cached and cached.get("data_version") == dataset.data_version \
            and cached.get("engine_version") == analytics_engine.ENGINE_VERSION:
        return cached
    df = data_loader.load_dataset_frame(dataset)
    result = analytics_engine.run_analytics(df, dataset.profile, filters=filters, data_version=dataset.data_version)
    if not filters:
        dataset.analytics = result
        db.commit()
    return result


# ----------------------------------------------------------------------------- insights

def latest_insights(db: Session, dataset_id: int) -> list[Insight]:
    gen = db.scalar(select(Insight.generation_id).where(Insight.dataset_id == dataset_id)
                    .order_by(Insight.created_at.desc(), Insight.id.desc()).limit(1))
    if gen is None:
        return []
    return list(db.scalars(select(Insight).where(Insight.generation_id == gen).order_by(Insight.id)))


def insights_payload(rows: list[Insight]) -> dict:
    if not rows:
        return {"generation_id": None, "source": None, "items": [], "generated_at": None}
    meta = rows[0].meta or {}
    return {
        "generation_id": rows[0].generation_id,
        "source": meta.get("source"),
        "fallback_reason": meta.get("fallback_reason"),
        "validation": meta.get("validation"),
        "filters": meta.get("filters"),
        "generated_at": rows[0].created_at.isoformat(),
        "items": [{"id": r.id, "type": r.insight_type, "text": r.content, "evidence": (r.meta or {}).get("evidence", []),
                   "values": (r.meta or {}).get("values", {})} for r in rows],
    }


def generate_insights(db: Session, dataset: Dataset, user: User, *, use_llm: bool = True,
                      filters: list[dict] | None = None) -> dict:
    analytics = get_analytics(db, dataset, filters)
    allow = use_llm and llm_available_for(user)
    res = insight_engine.generate_insights(dataset.dataset_name, analytics, allow_llm=allow)
    for i, item in enumerate(res["items"]):
        meta = {"evidence": item.get("evidence", []), "values": item.get("values", {})}
        if i == 0:
            meta.update(source=res["source"], fallback_reason=res["fallback_reason"], validation=res["validation"],
                        filters=filters or [], data_version=dataset.data_version)
        db.add(Insight(dataset_id=dataset.id, generation_id=res["generation_id"], insight_type=item["type"],
                       content=item["text"], meta=meta))
    db.commit()
    return insights_payload(latest_insights(db, dataset.id))


# ----------------------------------------------------------------------------- reports

REPORT_TYPES = {"pdf": "pdf", "xlsx": "xlsx", "excel": "xlsx", "csv": "csv", "cleaned_csv": "csv"}


def generate_report(db: Session, dataset: Dataset, user: User, report_type: str,
                    filters: list[dict] | None = None) -> Report:
    if report_type not in REPORT_TYPES:
        raise ValidationFailed(f"Unsupported report type '{report_type}'. Use pdf, xlsx, csv or cleaned_csv.")
    report_type = "xlsx" if report_type == "excel" else report_type
    require_ready(dataset)
    ext = REPORT_TYPES[report_type]
    rel, path = file_service.report_target(user.id, ext)
    safe_name = "".join(ch if ch.isalnum() or ch in "-_ " else "_" for ch in dataset.dataset_name).strip()[:60] or "dataset"
    suffix = {"pdf": "report", "xlsx": "report", "csv": "summary", "cleaned_csv": "data"}[report_type]
    file_name = f"{safe_name}_{suffix}.{ext}"
    try:
        if report_type == "cleaned_csv":
            report_engine.build_cleaned_csv(path, data_loader.load_dataset_frame(dataset))
        else:
            analytics = get_analytics(db, dataset, filters)
            profile = dataset.profile
            rows = latest_insights(db, dataset.id)
            if not rows:
                generate_insights(db, dataset, user, use_llm=False)
                rows = latest_insights(db, dataset.id)
            insights = [{"type": r.insight_type, "text": r.content, "evidence": (r.meta or {}).get("evidence", [])} for r in rows]
            ds = {"dataset_name": dataset.dataset_name, "original_filename": dataset.original_filename,
                  "selected_sheet": dataset.selected_sheet, "cleaned": bool(dataset.cleaned_path)}
            report_engine.BUILDERS[report_type](path, ds, profile, analytics, insights)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    report = Report(dataset_id=dataset.id, user_id=user.id, report_type=report_type, file_path=rel,
                    file_name=file_name, file_size=path.stat().st_size)
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


def new_id() -> str:
    return str(uuid.uuid4())
