from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, JSONType, UpdatedMixin


class Dashboard(UpdatedMixin, Base):
    __tablename__ = "dashboards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True, nullable=False)
    dashboard_name: Mapped[str] = mapped_column(String(255), nullable=False)
    dashboard_config: Mapped[dict] = mapped_column(JSONType, nullable=False)
