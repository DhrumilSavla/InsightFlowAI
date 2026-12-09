from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.dataset import FilterSpec


class AnalyticsRequest(BaseModel):
    filters: list[FilterSpec] = Field(default_factory=list, max_length=20)
    background: bool = False


class InsightRequest(BaseModel):
    filters: list[FilterSpec] = Field(default_factory=list, max_length=20)
    use_llm: bool = True
    background: bool = False


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    session_id: str | None = Field(default=None, max_length=36)


class DashboardCreate(BaseModel):
    dataset_id: int
    dashboard_name: str = Field(min_length=1, max_length=255)
    dashboard_config: dict | None = None


class DashboardUpdate(BaseModel):
    dashboard_name: str | None = Field(default=None, min_length=1, max_length=255)
    dashboard_config: dict | None = None


class DashboardOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_id: int
    dashboard_name: str
    dashboard_config: dict
    created_at: datetime
    updated_at: datetime


class ReportRequest(BaseModel):
    report_type: str = Field(default="pdf", pattern="^(pdf|xlsx|excel|csv|cleaned_csv)$")
    filters: list[FilterSpec] = Field(default_factory=list, max_length=20)
    background: bool = False


class ReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_id: int
    report_type: str
    file_name: str
    file_size: int
    generated_at: datetime
