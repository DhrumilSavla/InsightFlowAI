"""Shared FastAPI dependencies: DB session, current user, and ownership-checked resource loaders."""

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import AuthError, NotFoundError
from app.core.security import decode_access_token
from app.database.connection import get_db
from app.models import Dashboard, Dataset, Report, User

bearer = HTTPBearer(auto_error=False)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthError("Not authenticated.")
    payload = decode_access_token(credentials.credentials)
    if not payload:
        raise AuthError("Invalid or expired token.")
    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError):
        raise AuthError("Invalid token.") from None
    user = db.get(User, user_id)
    if user is None or not user.is_active or payload.get("tv") != user.token_version:
        raise AuthError("Invalid or expired token.")
    request.state.user_id = user.id
    return user


# Ownership checks return 404 (not 403) so the existence of other users' resources is not revealed.

def get_owned_dataset(dataset_id: int, user: User, db: Session) -> Dataset:
    ds = db.scalar(select(Dataset).where(Dataset.id == dataset_id, Dataset.user_id == user.id))
    if ds is None:
        raise NotFoundError("Dataset not found.")
    return ds


def get_owned_dashboard(dashboard_id: int, user: User, db: Session) -> Dashboard:
    d = db.scalar(select(Dashboard).where(Dashboard.id == dashboard_id, Dashboard.user_id == user.id))
    if d is None:
        raise NotFoundError("Dashboard not found.")
    return d


def get_owned_report(report_id: int, user: User, db: Session) -> Report:
    r = db.scalar(select(Report).where(Report.id == report_id, Report.user_id == user.id))
    if r is None:
        raise NotFoundError("Report not found.")
    return r
