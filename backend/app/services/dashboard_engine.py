"""Dashboard configuration: combines profile, KPIs, charts, filters and insights into one JSON config
(persisted as JSONB). Configs reference KPI/chart ids so data is always recomputed from the current
dataset version rather than stored stale."""

from app.core.exceptions import ValidationFailed

CONFIG_VERSION = 1
WIDGET_TYPES = {"kpi", "chart", "insights", "anomalies", "table"}


def default_config(analytics: dict) -> dict:
    kpis = [k["id"] for k in analytics.get("kpis", []) if k["status"] == "calculated"][:8]
    charts = [c["id"] for c in analytics.get("charts", [])][:6]
    layout = []
    for i, kid in enumerate(kpis):
        layout.append({"widget_id": f"w_kpi_{i}", "type": "kpi", "ref": kid, "x": (i % 4) * 3, "y": (i // 4) * 2, "w": 3, "h": 2})
    y0 = ((len(kpis) + 3) // 4) * 2
    for i, cid in enumerate(charts):
        layout.append({"widget_id": f"w_chart_{i}", "type": "chart", "ref": cid, "x": (i % 2) * 6, "y": y0 + (i // 2) * 5, "w": 6, "h": 5})
    y1 = y0 + ((len(charts) + 1) // 2) * 5
    layout.append({"widget_id": "w_insights", "type": "insights", "ref": None, "x": 0, "y": y1, "w": 6, "h": 6})
    layout.append({"widget_id": "w_anomalies", "type": "anomalies", "ref": None, "x": 6, "y": y1, "w": 6, "h": 6})
    return {
        "version": CONFIG_VERSION,
        "kpis": kpis,
        "charts": charts,
        "filters": [],
        "layout": layout,
        "chart_overrides": {},  # chart_id -> {"type": ..., "title": ...}
        "show_insights": True,
        "show_anomalies": True,
    }


def validate_config(config: dict) -> dict:
    if not isinstance(config, dict):
        raise ValidationFailed("dashboard_config must be an object.")
    cfg = {**default_config({}), **config}
    if not isinstance(cfg["kpis"], list) or not isinstance(cfg["charts"], list):
        raise ValidationFailed("kpis and charts must be lists of ids.")
    if len(cfg["kpis"]) > 40 or len(cfg["charts"]) > 30:
        raise ValidationFailed("Too many widgets in dashboard.")
    if not isinstance(cfg["filters"], list) or len(cfg["filters"]) > 20:
        raise ValidationFailed("filters must be a list (max 20).")
    for f in cfg["filters"]:
        if not isinstance(f, dict) or "column" not in f:
            raise ValidationFailed("Each filter needs a column.")
    for w in cfg.get("layout") or []:
        if not isinstance(w, dict) or w.get("type") not in WIDGET_TYPES:
            raise ValidationFailed("Invalid layout widget.")
    cfg["version"] = CONFIG_VERSION
    return cfg


def resolve(config: dict, analytics: dict) -> dict:
    """Materialise the widgets referenced in a config from (possibly filtered) analytics."""
    kpi_map = {k["id"]: k for k in analytics.get("kpis", [])}
    chart_map = {c["id"]: c for c in analytics.get("charts", [])}
    charts = []
    for cid in config.get("charts", []):
        c = chart_map.get(cid)
        if c is None:
            continue
        ov = (config.get("chart_overrides") or {}).get(cid) or {}
        c = {**c, **{k: v for k, v in ov.items() if k in ("type", "title")}}
        charts.append(c)
    return {
        "kpis": [kpi_map[k] for k in config.get("kpis", []) if k in kpi_map],
        "charts": charts,
        "missing_refs": [r for r in config.get("kpis", []) if r not in kpi_map] + [r for r in config.get("charts", []) if r not in chart_map],
        "anomalies": analytics.get("anomalies") if config.get("show_anomalies", True) else None,
        "row_count": analytics.get("row_count"),
        "total_row_count": analytics.get("total_row_count"),
        "empty": analytics.get("empty", False),
    }
