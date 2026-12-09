"""Application configuration loaded from environment variables (and an optional .env file)."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]  # backend/


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- Application -----------------------------------------------------
    APP_NAME: str = "InsightFlow AI"
    ENVIRONMENT: str = "development"
    API_V1_PREFIX: str = "/api/v1"
    # Comma-separated in the environment, e.g. CORS_ORIGINS=http://localhost:3000,https://app.example.com
    CORS_ORIGINS: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["http://localhost:3000"])
    LOG_LEVEL: str = "INFO"

    # --- Security --------------------------------------------------------
    SECRET_KEY: str = "change-me-in-production-this-is-only-for-local-dev"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 12
    RATE_LIMIT_PER_MINUTE: int = 30  # applied to resource-intensive endpoints
    LOGIN_RATE_LIMIT_PER_MINUTE: int = 10

    # --- Database --------------------------------------------------------
    # PostgreSQL in Docker: postgresql+psycopg://user:pass@db:5432/insightflow
    DATABASE_URL: str = f"sqlite:///{(BASE_DIR / 'insightflow.db').as_posix()}"

    # --- Storage & limits ------------------------------------------------
    UPLOAD_DIR: Path = BASE_DIR / "uploads"
    REPORT_DIR: Path = BASE_DIR / "generated_reports"
    MAX_UPLOAD_MB: int = 50
    MAX_ROWS: int = 1_000_000
    MAX_COLUMNS: int = 300
    PROCESSING_TIMEOUT_SECONDS: int = 300
    QUERY_TIMEOUT_SECONDS: int = 15
    DUCKDB_MEMORY_LIMIT: str = "512MB"
    PREVIEW_ROWS: int = 50

    # --- Background processing --------------------------------------------
    CELERY_ENABLED: bool = False
    REDIS_URL: str = "redis://localhost:6379/0"

    # --- AI / LLM --------------------------------------------------------
    LLM_PROVIDER: str = "none"  # none | openai | gemini
    OPENAI_API_KEY: str | None = None
    OPENAI_MODEL: str = "gpt-4o-mini"
    OPENAI_BASE_URL: str = "https://api.openai.com/v1"
    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-flash-latest"
    # Tried in order when the main model is overloaded or retired (comma-separated).
    GEMINI_FALLBACK_MODELS: str = "gemini-flash-lite-latest"
    LLM_TIMEOUT_SECONDS: int = 45
    # Keep LLM usage inside free-tier quotas; beyond these, features use the rule-based engine.
    LLM_MAX_REQUESTS_PER_MINUTE: int = 8
    LLM_MAX_REQUESTS_PER_DAY: int = 200

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            if v.strip().startswith("["):
                return json.loads(v)
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @model_validator(mode="after")
    def _require_real_secret(self):
        if self.ENVIRONMENT.lower() == "production" and (self.SECRET_KEY.startswith("change-me") or len(self.SECRET_KEY) < 32):
            raise ValueError("Set SECRET_KEY to a random value of at least 32 characters in production.")
        return self

    @property
    def max_upload_bytes(self) -> int:
        return self.MAX_UPLOAD_MB * 1024 * 1024

    @property
    def llm_configured(self) -> bool:
        p = self.LLM_PROVIDER.lower()
        return (p == "openai" and bool(self.OPENAI_API_KEY)) or (p == "gemini" and bool(self.GEMINI_API_KEY))


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    s.REPORT_DIR.mkdir(parents=True, exist_ok=True)
    return s


settings = get_settings()
