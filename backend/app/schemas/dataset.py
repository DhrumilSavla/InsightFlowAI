from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_name: str
    original_filename: str
    file_type: str
    file_size: int
    sheet_names: list[str] | None
    selected_sheet: str | None
    encoding: str | None
    delimiter: str | None
    row_count: int | None
    column_count: int | None
    processing_status: str
    error_message: str | None
    has_cleaned_version: bool = False
    data_version: int
    created_at: datetime
    updated_at: datetime


class UploadResponse(BaseModel):
    dataset: DatasetOut
    task_id: str | None = None
    requires_sheet_selection: bool = False


class SheetSelect(BaseModel):
    sheet_name: str = Field(min_length=1, max_length=255)


class DatasetRename(BaseModel):
    dataset_name: str = Field(min_length=1, max_length=255)


class PreviewResponse(BaseModel):
    columns: list[dict]
    rows: list[dict]
    total_rows: int
    offset: int
    limit: int
    version: Literal["original", "cleaned"]


class FilterSpec(BaseModel):
    column: str = Field(max_length=255)
    op: str = "eq"
    value: Any = None


class CleanRequest(BaseModel):
    operations: list[dict] = Field(min_length=1, max_length=30)
    reset: bool = Field(default=False, description="Start from the original parsed data instead of the current cleaned copy.")


class TaskRef(BaseModel):
    task_id: str
    status: str
