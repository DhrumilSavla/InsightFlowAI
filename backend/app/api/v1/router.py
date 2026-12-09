from fastapi import APIRouter

from app.api.v1 import analytics, auth, chat, dashboards, datasets, insights, reports, tasks, users

api_router = APIRouter()
for module in (auth, users, datasets, analytics, insights, chat, dashboards, reports, tasks):
    api_router.include_router(module.router)
