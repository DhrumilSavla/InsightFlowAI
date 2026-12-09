from sqlalchemy import BigInteger, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, JSONType, UpdatedMixin


class ProcessingStatus:
    UPLOADED = "UPLOADED"
    AWAITING_SHEET = "AWAITING_SHEET_SELECTION"
    PROCESSING = "PROCESSING"
    READY = "READY"
    FAILED = "FAILED"


class Dataset(UpdatedMixin, Base):
    __tablename__ = "datasets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    dataset_name: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(10), nullable=False)  # csv | xls | xlsx
    file_size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    storage_path: Mapped[str] = mapped_column(String(500), nullable=False)  # original upload (never modified)
    parsed_path: Mapped[str | None] = mapped_column(String(500))  # parsed, typed working copy (parquet)
    cleaned_path: Mapped[str | None] = mapped_column(String(500))  # cleaned copy (parquet)
    sheet_names: Mapped[list | None] = mapped_column(JSONType)
    selected_sheet: Mapped[str | None] = mapped_column(String(255))
    encoding: Mapped[str | None] = mapped_column(String(40))
    delimiter: Mapped[str | None] = mapped_column(String(5))
    row_count: Mapped[int | None] = mapped_column(Integer)
    column_count: Mapped[int | None] = mapped_column(Integer)
    processing_status: Mapped[str] = mapped_column(String(40), default=ProcessingStatus.UPLOADED, index=True, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text)
    profile: Mapped[dict | None] = mapped_column(JSONType)  # cached profile of the active data version
    analytics: Mapped[dict | None] = mapped_column(JSONType)  # cached analytics result
    data_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # bumps on parse/clean

    owner = relationship("User", back_populates="datasets")
    columns = relationship(
        "DatasetColumn", back_populates="dataset", cascade="all, delete-orphan",
        passive_deletes=True, order_by="DatasetColumn.position",
    )
