"""Analytics orchestrator: runs KPI, chart, statistical and anomaly engines over a dataset version."""

import logging
from datetime import datetime, timezone

import pandas as pd

from app.services import anomaly_detector, chart_engine, kpi_engine, statistical_engine
from app.services import data_profiler as P
from app.services.analytics_common import apply_filters
from app.utils.serialization import deep_native

logger = logging.getLogger("insightflow.analytics")
ENGINE_VERSION = "1.0.0"


def filter_options(df: pd.DataFrame, profile: dict) -> list[dict]:
    """Filters the dashboard can offer: low-cardinality categories, date ranges, numeric ranges."""
    out = []
    for c in profile["columns"]:
        t = c["detected_type"]
        if t in ("categorical", "boolean") and 2 <= c["unique_count"] <= 100:
            values = df[c["name"]].dropna().astype(str).value_counts().index.tolist()[:100]
            out.append({"column": c["name"], "label": c["label"], "kind": "category", "values": values})
        elif t == "datetime" and c.get("datetime"):
            out.append({"column": c["name"], "label": c["label"], "kind": "date",
                        "min": c["datetime"]["min"], "max": c["datetime"]["max"]})
        elif t == "numeric" and c.get("numeric"):
            out.append({"column": c["name"], "label": c["label"], "kind": "number",
                        "min": c["numeric"]["min"], "max": c["numeric"]["max"]})
    return out


def _filtered(df: pd.DataFrame, profile: dict, filters: list[dict] | None) -> tuple[pd.DataFrame, dict]:
    if not filters:
        return df, profile
    fdf = apply_filters(df, filters)
    overrides = {c["name"]: c["detected_type"] for c in profile["columns"]}
    fprofile = P.profile_dataframe(fdf, overrides) if len(fdf) else None
    return fdf, fprofile


def run_analytics(df: pd.DataFrame, profile: dict, *, filters: list[dict] | None = None, data_version: int = 0) -> dict:
    fdf, fprofile = _filtered(df, profile, filters)
    base = {
        "engine_version": ENGINE_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "data_version": data_version,
        "filters": filters or [],
        "row_count": int(len(fdf)),
        "total_row_count": int(len(df)),
    }
    if fprofile is None or len(fdf) == 0:
        return {**base, "empty": True, "message": "No rows match the selected filters.",
                "kpis": [], "charts": [], "statistics": {}, "anomalies": {"items": [], "total_detected": 0}}

    statistics = statistical_engine.run_statistics(fdf, fprofile)
    kpis = kpi_engine.recommend_kpis(fdf, fprofile)
    charts = chart_engine.recommend_charts(fdf, fprofile, statistics.get("correlation"))
    anomalies = anomaly_detector.detect_anomalies(fdf, fprofile)
    result = {
        **base,
        "empty": False,
        "dataset_overview": {
            "row_count": fprofile["row_count"],
            "column_count": fprofile["column_count"],
            "missing_pct": fprofile["missing_pct"],
            "duplicate_rows": fprofile["duplicate_rows"],
            "quality_score": fprofile["quality_score"],
            "columns_by_type": fprofile["columns_by_type"],
            "warnings": fprofile["warnings"],
        },
        "kpis": kpis,
        "charts": charts,
        "statistics": statistics,
        "anomalies": anomalies,
    }
    return deep_native(result)
