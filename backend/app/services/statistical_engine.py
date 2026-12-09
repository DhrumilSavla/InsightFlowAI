"""Deterministic statistical analysis: descriptives, correlation, distributions, group-wise
aggregation, time-series summaries with moving averages and trend estimation."""

import numpy as np
import pandas as pd

from app.services import data_profiler as P
from app.services.analytics_common import bucket, pct_change, period_label, safe_div
from app.utils.serialization import round_or_none

MAX_CORR_COLUMNS = 15


def correlation_analysis(df: pd.DataFrame, profile: dict) -> dict:
    cols = [c["name"] for c in P.columns_of(profile, "numeric")][:MAX_CORR_COLUMNS]
    if len(cols) < 2:
        return {"columns": cols, "matrix": [], "top_pairs": [], "note": "Fewer than two numeric columns."}
    num = df[cols].apply(pd.to_numeric, errors="coerce")
    corr = num.corr(method="pearson", min_periods=10)
    pairs = []
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            r = corr.loc[a, b]
            if pd.isna(r):
                continue
            n = int(num[[a, b]].dropna().shape[0])
            ar = abs(r)
            strength = "very strong" if ar >= 0.8 else "strong" if ar >= 0.6 else "moderate" if ar >= 0.4 else "weak" if ar >= 0.2 else "negligible"
            pairs.append({"column_a": a, "column_b": b, "r": round(float(r), 4), "n": n,
                          "strength": strength, "direction": "positive" if r > 0 else "negative"})
    pairs.sort(key=lambda p: -abs(p["r"]))
    matrix = [{"column": a, **{b: round_or_none(corr.loc[a, b], 3) for b in cols}} for a in cols]
    return {"columns": cols, "matrix": matrix, "top_pairs": pairs[:10],
            "note": "Correlation describes association, not causation."}


def distribution_analysis(df: pd.DataFrame, column: str, bins: int = 12) -> dict:
    v = pd.to_numeric(df[column], errors="coerce").dropna()
    if v.empty:
        return {"column": column, "bins": [], "shape": "unknown"}
    nb = int(min(bins, max(3, np.sqrt(v.size))))
    if v.nunique() <= nb:
        counts = v.value_counts().sort_index()
        hist = [{"bin": str(round_or_none(k)), "start": round_or_none(k), "end": round_or_none(k), "count": int(c)}
                for k, c in counts.items()]
    else:
        counts, edges = np.histogram(v, bins=nb)
        hist = [{"bin": f"{_short(edges[i])}–{_short(edges[i + 1])}", "start": round_or_none(edges[i]),
                 "end": round_or_none(edges[i + 1]), "count": int(counts[i])} for i in range(len(counts))]
    skew = float(v.skew()) if v.size > 2 else 0.0
    shape = ("right-skewed" if skew > 1 else "left-skewed" if skew < -1
             else "moderately skewed" if abs(skew) > 0.5 else "approximately symmetric")
    return {"column": column, "bins": hist, "skewness": round(skew, 3), "shape": shape, "count": int(v.size)}


def _short(x: float) -> str:
    ax = abs(x)
    if ax >= 1e9:
        return f"{x / 1e9:.1f}B"
    if ax >= 1e6:
        return f"{x / 1e6:.1f}M"
    if ax >= 1e3:
        return f"{x / 1e3:.1f}K"
    return f"{x:.2f}".rstrip("0").rstrip(".") if ax < 100 else f"{x:.0f}"


def group_aggregate(df: pd.DataFrame, group_col: str, measure: str | None, agg: str = "sum",
                    limit: int | None = 15) -> dict:
    """Aggregate a measure (or count) by a dimension, with shares of total."""
    d = df[[group_col] + ([measure] if measure else [])].copy()
    d[group_col] = d[group_col].astype("string").fillna("(missing)")
    if measure:
        d[measure] = pd.to_numeric(d[measure], errors="coerce")
        g = d.groupby(group_col, dropna=False)[measure]
        series = {"sum": g.sum, "mean": g.mean, "median": g.median, "min": g.min, "max": g.max, "count": g.count}[agg]()
    else:
        series = d.groupby(group_col, dropna=False).size().astype(float)
        agg = "count"
    series = series.sort_values(ascending=False)
    total = float(series.sum()) if agg in ("sum", "count") else None
    groups_total = len(series)
    rows = []
    shown = series if limit is None else series.head(limit)
    for k, v in shown.items():
        share = safe_div(v, total) if total else None
        rows.append({"group": str(k), "value": round_or_none(v),
                     "share_pct": round(share * 100, 2) if share is not None else None})
    other = None
    if limit is not None and groups_total > limit and agg in ("sum", "count"):
        other = round_or_none(series.iloc[limit:].sum())
    return {"group_column": group_col, "measure": measure, "aggregation": agg, "rows": rows,
            "groups_total": groups_total, "other_value": other, "total": round_or_none(total)}


def _linear_trend(values: np.ndarray) -> dict:
    n = len(values)
    if n < 3:
        return {"direction": "insufficient data", "slope": None, "r_squared": None}
    x = np.arange(n, dtype=float)
    y = values.astype(float)
    slope, intercept = np.polyfit(x, y, 1)
    pred = slope * x + intercept
    ss_res = float(np.sum((y - pred) ** 2))
    ss_tot = float(np.sum((y - y.mean()) ** 2))
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    mean = abs(float(y.mean())) or 1.0
    rel = slope / mean * 100  # % of mean per period
    if r2 < 0.2 or abs(rel) < 1:
        direction = "flat / no clear trend"
    else:
        direction = "increasing" if slope > 0 else "decreasing"
    return {"direction": direction, "slope": round(float(slope), 4), "relative_slope_pct": round(float(rel), 2),
            "r_squared": round(float(r2), 3)}


def time_series(df: pd.DataFrame, date_col: str, measure: str | None, granularity: str,
                agg: str = "sum", window: int = 3) -> dict:
    d = df[[date_col] + ([measure] if measure else [])].copy()
    d["_p"] = bucket(d[date_col], granularity)
    d = d.dropna(subset=["_p"])
    if measure:
        d[measure] = pd.to_numeric(d[measure], errors="coerce")
        g = d.groupby("_p")[measure]
        s = (g.sum(min_count=1) if agg == "sum" else g.mean() if agg == "mean" else g.count())
    else:
        s = d.groupby("_p").size().astype(float)
        agg = "count"
    s = s.sort_index()
    if s.empty:
        return {"date_column": date_col, "measure": measure, "granularity": granularity, "points": [], "trend": _linear_trend(np.array([]))}
    ma = s.rolling(window=window, min_periods=window).mean()
    points = []
    prev = None
    for ts, v in s.items():
        points.append({
            "period": period_label(ts, granularity),
            "period_start": ts.isoformat(),
            "value": round_or_none(v),
            "moving_avg": round_or_none(ma.loc[ts]),
            "change_pct": round_or_none(pct_change(v, prev), 2) if prev is not None and not pd.isna(v) else None,
        })
        prev = None if pd.isna(v) else v
    valid = s.dropna()
    best = valid.idxmax() if not valid.empty else None
    worst = valid.idxmin() if not valid.empty else None
    first, last = (valid.iloc[0], valid.iloc[-1]) if len(valid) >= 2 else (None, None)
    return {
        "date_column": date_col, "measure": measure, "aggregation": agg, "granularity": granularity,
        "moving_average_window": window, "points": points, "trend": _linear_trend(valid.to_numpy()),
        "periods": len(points),
        "best_period": {"period": period_label(best, granularity), "value": round_or_none(valid[best])} if best is not None else None,
        "worst_period": {"period": period_label(worst, granularity), "value": round_or_none(valid[worst])} if worst is not None else None,
        "overall_change_pct": round_or_none(pct_change(last, first), 2) if first is not None else None,
    }


def descriptive_summary(profile: dict) -> list[dict]:
    rows = []
    for c in P.columns_of(profile, "numeric"):
        n = c.get("numeric") or {}
        rows.append({"column": c["name"], **{k: n.get(k) for k in
                     ("count", "mean", "median", "std", "variance", "min", "q1", "q3", "max", "skewness")}})
    return rows


def run_statistics(df: pd.DataFrame, profile: dict) -> dict:
    out: dict = {"descriptive": descriptive_summary(profile), "correlation": correlation_analysis(df, profile)}
    ms = P.measures(profile)
    dims = P.dimensions(profile, max_card=30)
    dates = P.date_columns(profile)
    primary = ms[0]["name"] if ms else None
    primary_agg = "sum" if ms and P.is_additive(ms[0]) else "mean"
    out["distributions"] = [distribution_analysis(df, m["name"]) for m in ms[:4]]
    out["group_aggregations"] = [group_aggregate(df, d["name"], primary, primary_agg if primary else "count") for d in dims[:3]]
    out["time_series"] = []
    if dates:
        dc = dates[0]
        gran = dc["datetime"]["recommended_granularity"]
        m, agg = P.time_measure(ms[0] if ms else None, dc)
        out["time_series"].append(time_series(df, dc["name"], m["name"] if m else None, gran, agg))
    return out
