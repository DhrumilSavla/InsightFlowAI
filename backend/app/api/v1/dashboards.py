from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user, get_owned_dashboard, get_owned_dataset
from app.database.connection import get_db
from app.models import Dashboard, Dataset, User
from app.schemas.misc import DashboardCreate, DashboardOut, DashboardUpdate
from app.services import dashboard_engine, pipeline

router = APIRouter(prefix="/dashboards", tags=["dashboards"])


@router.post("", response_model=DashboardOut, status_code=status.HTTP_201_CREATED)
def create(body: DashboardCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ds = get_owned_dataset(body.dataset_id, user, db)
    if body.dashboard_config is None:
        config = dashboard_engine.default_config(pipeline.get_analytics(db, ds))
    else:
        config = dashboard_engine.validate_config(body.dashboard_config)
    d = Dashboard(user_id=user.id, dataset_id=ds.id, dashboard_name=body.dashboard_name.strip(), dashboard_config=config)
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


@router.get("")
def list_dashboards(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(select(Dashboard, Dataset.dataset_name).join(Dataset, Dataset.id == Dashboard.dataset_id)
                      .where(Dashboard.user_id == user.id).order_by(Dashboard.updated_at.desc()))
    return [{**DashboardOut.model_validate(d).model_dump(mode="json"), "dataset_name": name} for d, name in rows]


@router.get("/{dashboard_id}")
def get(dashboard_id: int, resolve: bool = True, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = get_owned_dashboard(dashboard_id, user, db)
    out = {**DashboardOut.model_validate(d).model_dump(mode="json")}
    ds = get_owned_dataset(d.dataset_id, user, db)
    out["dataset_name"] = ds.dataset_name
    if resolve:
        analytics = pipeline.get_analytics(db, ds, d.dashboard_config.get("filters") or None)
        out["data"] = dashboard_engine.resolve(d.dashboard_config, analytics)
        out["insights"] = pipeline.insights_payload(pipeline.latest_insights(db, ds.id))
    return out


@router.put("/{dashboard_id}", response_model=DashboardOut)
def update(dashboard_id: int, body: DashboardUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = get_owned_dashboard(dashboard_id, user, db)
    if body.dashboard_name is not None:
        d.dashboard_name = body.dashboard_name.strip()
    if body.dashboard_config is not None:
        d.dashboard_config = dashboard_engine.validate_config(body.dashboard_config)
    db.commit()
    db.refresh(d)
    return d


@router.delete("/{dashboard_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete(dashboard_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    d = get_owned_dashboard(dashboard_id, user, db)
    db.delete(d)
    db.commit()
