from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Incremented on logout so previously issued tokens stop working.
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Explicit consent before any dataset summary is sent to an external LLM provider.
    llm_consent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    datasets = relationship("Dataset", back_populates="owner", cascade="all, delete-orphan", passive_deletes=True)
