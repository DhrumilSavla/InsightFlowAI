"""InsightFlow AI — FastAPI application entry point."""

import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.exceptions import register_exception_handlers

logging.basicConfig(level=settings.LOG_LEVEL, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def create_app() -> FastAPI:
    if settings.ENVIRONMENT == "production" and settings.SECRET_KEY.startswith("change-me"):
        raise RuntimeError("SECRET_KEY must be set in production.")
    app = FastAPI(
        title=settings.APP_NAME,
        version="1.0.0",
        description="Automated business intelligence: upload CSV/Excel, get profiling, KPIs, charts, "
                    "anomalies, AI-assisted insights, chat with your data and reports.",
        openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
        docs_url="/docs",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=False,  # bearer tokens, no cookies
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Content-Disposition"],
    )

    @app.middleware("http")
    async def security_headers(request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    register_exception_handlers(app)
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    @app.get("/api/v1/health", tags=["health"])
    def health():
        return {"status": "ok", "app": settings.APP_NAME}

    return app


app = create_app()
