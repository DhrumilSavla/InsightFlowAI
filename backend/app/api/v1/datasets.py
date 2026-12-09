from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.dependencies import get_current_user, get_owned_dataset
from app.core.exceptions import PayloadTooLarge, ValidationFailed
from app.core.rate_limit import rate_limit_user
from app.database.connection import get_db
from app.models import CleaningRun, Dataset, ProcessingStatus, Report, User
from app.schemas.dataset import CleanRequest, DatasetOut, DatasetRename, PreviewResponse, SheetSelect, UploadResponse
from app.services import data_cleaner, data_loader, data_profiler, file_service, job_service, pipeline
from app.utils.serialization import df_to_records

router = APIRouter(prefix="/datasets", tags=["datasets"])


def ds_out(ds: Dataset) -> DatasetOut:
    out = DatasetOut.model_validate(ds)
    out.has_cleaned_version = bool(ds.cleaned_path)
    return out


async def _read_limited(file: UploadFile) -> bytes:
    limit = settings.max_upload_bytes
    chunks, size = [], 0
    while chunk := await file.read(1024 * 1024):
        size += len(chunk)
        if size > limit:
            raise PayloadTooLarge(f"File exceeds the {settings.MAX_UPLOAD_MB} MB limit.")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/upload", response_model=UploadResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[rate_limit_user("upload", 20)])
async def upload_dataset(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    dataset_name: str | None = Form(default=None, max_length=255),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    display = file_service.safe_display_name(file.filename)
    data = await _read_limited(file)
    rel, ftype, size = file_service.save_upload(user.id, display, data)
    ds = Dataset(user_id=user.id, dataset_name=(dataset_name or display.rsplit(".", 1)[0]).strip()[:255] or display,
                 original_filename=display, file_type=ftype, file_size=size, storage_path=rel,
                 processing_status=ProcessingStatus.UPLOADED)
    if ftype in ("xlsx", "xls"):
        try:
            sheets = data_loader.list_sheets(file_service.upload_path(rel), ftype)
        except ValidationFailed:
            file_service.delete_quietly(settings.UPLOAD_DIR, rel)
            raise
        if not sheets:
            file_service.delete_quietly(settings.UPLOAD_DIR, rel)
            raise ValidationFailed("The workbook contains no worksheets.", code="empty_dataset")
        ds.sheet_names = sheets
        if len(sheets) > 1:
            ds.processing_status = ProcessingStatus.AWAITING_SHEET
        else:
            ds.selected_sheet = sheets[0]
    db.add(ds)
    db.commit()
    db.refresh(ds)
    if ds.processing_status == ProcessingStatus.AWAITING_SHEET:
        return UploadResponse(dataset=ds_out(ds), requires_sheet_selection=True)
    ds.processing_status = ProcessingStatus.PROCESSING
    db.commit()
    job = job_service.create_job(db, user.id, ds.id, "ingest")
    job_service.dispatch(job, background)
    return UploadResponse(dataset=ds_out(ds), task_id=job.id)


@router.get("", response_model=list[DatasetOut])
def list_datasets(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(Dataset).where(Dataset.user_id == user.id).order_by(Dataset.created_at.desc(), Dataset.id.desc()))
    return [ds_out(d) for d in rows]


@router.get("/{dataset_id}", response_model=DatasetOut)
def get_dataset(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return ds_out(get_owned_dataset(dataset_id, user, db))


@router.patch("/{dataset_id}", response_model=DatasetOut)
def rename_dataset(dataset_id: int, body: DatasetRename, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    ds.dataset_name = body.dataset_name.strip()
    db.commit()
    return ds_out(ds)


@router.get("/{dataset_id}/preview", response_model=PreviewResponse)
def preview(dataset_id: int, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500),
            version: str = Query("cleaned", pattern="^(original|cleaned)$"),
            user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    use_original = version == "original" or not ds.cleaned_path
    df = data_loader.load_dataset_frame(ds, original=use_original)
    types = {c.column_name: c.detected_type for c in ds.columns}
    cols = [{"name": str(c), "detected_type": types.get(str(c)) or data_profiler.detect_type(df[c], str(c)),
             "dtype": str(df[c].dtype)} for c in df.columns]
    return PreviewResponse(columns=cols, rows=df_to_records(df.iloc[offset:offset + limit]), total_rows=len(df),
                           offset=offset, limit=limit, version="original" if use_original else "cleaned")


@router.get("/{dataset_id}/sheets")
def list_sheets(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    return {"file_type": ds.file_type, "sheets": ds.sheet_names or [], "selected_sheet": ds.selected_sheet}


@router.post("/{dataset_id}/select-sheet", response_model=UploadResponse)
def select_sheet(dataset_id: int, body: SheetSelect, background: BackgroundTasks,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    if ds.file_type not in ("xlsx", "xls"):
        raise ValidationFailed("Only Excel workbooks have sheets.")
    if body.sheet_name not in (ds.sheet_names or []):
        raise ValidationFailed(f"Sheet '{body.sheet_name}' does not exist in this workbook.", code="unknown_sheet")
    if ds.processing_status == ProcessingStatus.PROCESSING:
        raise ValidationFailed("The dataset is currently being processed; try again shortly.", code="busy")
    ds.selected_sheet = body.sheet_name
    ds.processing_status = ProcessingStatus.PROCESSING
    db.commit()
    job = job_service.create_job(db, user.id, ds.id, "ingest")
    job_service.dispatch(job, background)
    return UploadResponse(dataset=ds_out(ds), task_id=job.id)


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_dataset(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    files = [ds.storage_path, ds.parsed_path, ds.cleaned_path]
    report_files = list(db.scalars(select(Report.file_path).where(Report.dataset_id == ds.id)))
    db.delete(ds)
    db.commit()
    for f in files:
        file_service.delete_quietly(settings.UPLOAD_DIR, f)
    for f in report_files:
        file_service.delete_quietly(settings.REPORT_DIR, f)


# ----------------------------------------------------------------------------- profiling & cleaning

@router.get("/{dataset_id}/profile")
def get_profile(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    return {"dataset_id": ds.id, "data_version": ds.data_version, "is_cleaned": bool(ds.cleaned_path), **ds.profile}


@router.get("/{dataset_id}/clean/suggestions")
def cleaning_suggestions(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    return {"suggestions": data_cleaner.suggest_operations(ds.profile),
            "available_operations": sorted(data_cleaner.OPERATIONS)}


@router.post("/{dataset_id}/clean", dependencies=[rate_limit_user("clean")])
def clean_dataset(dataset_id: int, body: CleanRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Apply user-selected operations to a cleaned copy. The original upload is never modified."""
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    source = data_loader.load_dataset_frame(ds, original=body.reset)
    cleaned, summary = data_cleaner.apply_operations(source, body.operations)
    if cleaned.empty:
        raise ValidationFailed("These operations would remove every row; nothing was applied.", code="empty_result")
    rel, path = file_service.derived_path(user.id, ".parquet")
    data_loader.write_parquet(cleaned, path)
    old = ds.cleaned_path
    ds.cleaned_path = rel
    pipeline.set_profile(db, ds, data_profiler.profile_dataframe(cleaned))
    run = CleaningRun(dataset_id=ds.id, operations=body.operations, summary={**summary, "reset": body.reset})
    db.add(run)
    db.commit()
    if old:
        file_service.delete_quietly(settings.UPLOAD_DIR, old)
    return {"summary": summary, "run_id": run.id, "dataset": ds_out(ds), "profile": ds.profile}


@router.post("/{dataset_id}/clean/reset")
def reset_cleaning(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Discard the cleaned copy and return to the parsed original."""
    ds = get_owned_dataset(dataset_id, user, db)
    pipeline.require_ready(ds)
    if ds.cleaned_path:
        old = ds.cleaned_path
        ds.cleaned_path = None
        pipeline.set_profile(db, ds, data_profiler.profile_dataframe(data_loader.load_dataset_frame(ds, original=True)))
        db.add(CleaningRun(dataset_id=ds.id, operations=[{"op": "reset"}], summary={"reset": True, "steps": []}))
        db.commit()
        file_service.delete_quietly(settings.UPLOAD_DIR, old)
    return {"dataset": ds_out(ds)}


@router.get("/{dataset_id}/clean/history")
def cleaning_history(dataset_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(dataset_id, user, db)
    runs = db.scalars(select(CleaningRun).where(CleaningRun.dataset_id == ds.id).order_by(CleaningRun.created_at.desc(), CleaningRun.id.desc()))
    return {"history": [{"id": r.id, "operations": r.operations, "summary": r.summary, "created_at": r.created_at.isoformat()} for r in runs]}
