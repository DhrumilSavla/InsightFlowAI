from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.ai.llm_provider import get_provider
from app.core.config import settings
from app.core.dependencies import get_current_user
from app.database.connection import get_db
from app.models import User
from app.schemas.auth import AppInfo, UserOut, UserUpdate

router = APIRouter(tags=["users"])


@router.get("/users/me", response_model=UserOut)
def get_me(user: User = Depends(get_current_user)):
    return user


@router.patch("/users/me", response_model=UserOut)
def update_me(body: UserUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if body.name is not None:
        user.name = body.name.strip()
    if body.llm_consent is not None:
        user.llm_consent = body.llm_consent
    db.commit()
    db.refresh(user)
    return user


@router.get("/app/info", response_model=AppInfo)
def app_info(_: User = Depends(get_current_user)):
    """Non-secret capability flags the UI uses (e.g. whether AI features can use an LLM)."""
    provider = get_provider()
    return AppInfo(llm_configured=provider is not None, llm_provider=provider.name if provider else None,
                   celery_enabled=settings.CELERY_ENABLED, max_upload_mb=settings.MAX_UPLOAD_MB)
