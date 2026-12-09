"""Chart recommendation and chart-ready data preparation.

Each recommendation is a frontend-consumable JSON config:
  {id, type, title, description, reason, score, x, y[], series[], data[], meta}
Series keys in `data` are stable synthetic keys ("value", "s0", "m0"...) mapped to labels in
`series`, so arbitrary column names never need to be used as object keys by the frontend.
Rules avoid misleading charts: pies only for small, non-negative part-to-whole sets; sums only for
additive measures; lines only with at least 3 time periods.
"""

import numpy as np
import pandas as pd

from app.services import data_profiler as P
from app.services import statistical_engine as S
from app.services.analytics_common import bucket, period_label
from app.utils.serialization import round_or_none, to_native

MAX_CHARTS = 8
BAR_LIMIT = 15


def _agg_for(m: dict) -> str:
    return "sum" if P.is_additive(m) else "mean"


def _agg_label(agg: str) -> str:
    return {"sum": "Total", "mean": "Average", "count": "Count", "median": "Median"}[agg]


def _fmt(m: dict | None) -> str:
    if m is None:
        return "integer"
    h = set(m.get("semantic_hints", []))
    if "percentage" in h:
        return "percent"
    if "currency" in h:
        return "currency"
    return "number"


def _line(df, dcol, m, score) -> dict | None:
    gran = dcol["datetime"]["recommended_granularity"]
    m, agg = P.time_measure(m, dcol)
    ts = S.time_series(df, dcol["name"], m["name"] if m else None, gran, agg)
    if ts["periods"] < 3:
        return None
    label = m["label"] if m else "Records"
    title = f"{_agg_label(agg)} {label} by {gran.title()}" if m else f"Records by {gran.title()}"
    return {
        "id": f"line_{dcol['name']}_{m['name'] if m else 'count'}",
        "type": "line",
        "title": title,
        "description": f"{_agg_label(agg)} of {label} per {gran} with a 3-period moving average.",
        "reason": "A date column paired with a numeric measure is best shown as a trend over time.",
        "score": score,
        "x": {"field": "x", "label": dcol["label"], "column": dcol["name"], "type": "time"},
        "y": [{"field": "value", "label": f"{_agg_label(agg)} {label}", "column": m["name"] if m else None,
               "aggregation": agg, "format": _fmt(m)},
              {"field": "moving_avg", "label": "3-period moving average", "column": None, "aggregation": "moving_avg",
               "format": _fmt(m), "style": "dashed"}],
        "series": [],
        "data": [{"x": p["period"], "value": p["value"], "moving_avg": p["moving_avg"]} for p in ts["points"]],
        "meta": {"granularity": gran, "trend": ts["trend"], "overall_change_pct": ts["overall_change_pct"]},
    }


def _multi_line(df, dcol, m, dim, score) -> dict | None:
    gran = dcol["datetime"]["recommended_granularity"]
    m, agg = P.time_measure(m, dcol)
    if m is None:
        return None
    d = df[[dcol["name"], dim["name"], m["name"]]].copy()
    d["_p"] = bucket(d[dcol["name"]], gran)
    d[m["name"]] = pd.to_numeric(d[m["name"]], errors="coerce")
    d = d.dropna(subset=["_p", dim["name"]])
    top = d.groupby(dim["name"])[m["name"]].sum().sort_values(ascending=False).head(5).index.tolist()
    d = d[d[dim["name"]].isin(top)]
    pivot = d.pivot_table(index="_p", columns=dim["name"], values=m["name"], aggfunc=agg).sort_index()
    if len(pivot) < 3 or pivot.shape[1] < 2:
        return None
    series = [{"key": f"s{i}", "label": str(c)} for i, c in enumerate(pivot.columns)]
    data = []
    for ts, row in pivot.iterrows():
        rec = {"x": period_label(ts, gran)}
        for i, c in enumerate(pivot.columns):
            rec[f"s{i}"] = round_or_none(row[c])
        data.append(rec)
    return {
        "id": f"multiline_{dcol['name']}_{m['name']}_{dim['name']}",
        "type": "multi_line",
        "title": f"{_agg_label(agg)} {m['label']} by {gran.title()} and {dim['label']}",
        "description": f"Top {len(series)} {dim['label']} groups over time.",
        "reason": "Comparing how several categories evolve over the same time axis.",
        "score": score,
        "x": {"field": "x", "label": dcol["label"], "column": dcol["name"], "type": "time"},
        "y": [{"field": "value", "label": f"{_agg_label(agg)} {m['label']}", "column": m["name"], "aggregation": agg, "format": _fmt(m)}],
        "series": series, "data": data,
        "meta": {"granularity": gran, "series_column": dim["name"], "top_n": len(series)},
    }


def _bar(df, dim, m, score) -> dict | None:
    agg = _agg_for(m) if m else "count"
    g = S.group_aggregate(df, dim["name"], m["name"] if m else None, agg, limit=BAR_LIMIT)
    if len(g["rows"]) < 2:
        return None
    label = m["label"] if m else "Records"
    return {
        "id": f"bar_{dim['name']}_{m['name'] if m else 'count'}",
        "type": "bar",
        "title": f"{_agg_label(agg)} {label} by {dim['label']}" if m else f"Records by {dim['label']}",
        "description": f"{_agg_label(agg)} of {label} for each {dim['label']}, sorted descending"
                       + (f" (top {BAR_LIMIT} of {g['groups_total']})." if g["groups_total"] > BAR_LIMIT else "."),
        "reason": "Bar charts compare a measure across categories.",
        "score": score,
        "x": {"field": "x", "label": dim["label"], "column": dim["name"], "type": "category"},
        "y": [{"field": "value", "label": f"{_agg_label(agg)} {label}", "column": m["name"] if m else None,
               "aggregation": agg, "format": _fmt(m)}],
        "series": [],
        "data": [{"x": r["group"], "value": r["value"], "share_pct": r["share_pct"]} for r in g["rows"]],
        "meta": {"groups_total": g["groups_total"], "truncated": g["groups_total"] > BAR_LIMIT, "other_value": g["other_value"]},
    }


def _donut(df, dim, m, score) -> dict | None:
    if not (2 <= dim["unique_count"] <= 6):
        return None
    if m is not None:
        if not P.is_additive(m):
            return None
        v = pd.to_numeric(df[m["name"]], errors="coerce")
        if (v < 0).any():
            return None  # negative parts make a part-to-whole chart meaningless
    g = S.group_aggregate(df, dim["name"], m["name"] if m else None, "sum" if m else "count", limit=None)
    if len(g["rows"]) < 2 or not g["total"]:
        return None
    label = m["label"] if m else "Records"
    return {
        "id": f"donut_{dim['name']}_{m['name'] if m else 'count'}",
        "type": "donut",
        "title": f"Share of {label} by {dim['label']}",
        "description": f"How total {label} is split across {dim['label']}.",
        "reason": "A small set of categories that sum to a meaningful whole.",
        "score": score,
        "x": {"field": "x", "label": dim["label"], "column": dim["name"], "type": "category"},
        "y": [{"field": "value", "label": label, "column": m["name"] if m else None,
               "aggregation": "sum" if m else "count", "format": _fmt(m)}],
        "series": [],
        "data": [{"x": r["group"], "value": r["value"], "share_pct": r["share_pct"]} for r in g["rows"]],
        "meta": {"total": g["total"]},
    }


def _scatter(df, a, b, r, score) -> dict:
    d = df[[a["name"], b["name"]]].apply(pd.to_numeric, errors="coerce").dropna()
    sample = d.sample(n=min(len(d), 500), random_state=7) if len(d) > 500 else d
    return {
        "id": f"scatter_{a['name']}_{b['name']}",
        "type": "scatter",
        "title": f"{a['label']} vs {b['label']}",
        "description": f"Pearson correlation r = {r:.2f} (n = {len(d)}). Association, not causation.",
        "reason": "Two numeric measures with a notable correlation.",
        "score": score,
        "x": {"field": "x", "label": a["label"], "column": a["name"], "type": "number", "format": _fmt(a)},
        "y": [{"field": "y", "label": b["label"], "column": b["name"], "aggregation": "none", "format": _fmt(b)}],
        "series": [],
        "data": [{"x": round_or_none(x), "y": round_or_none(y)} for x, y in sample.itertuples(index=False)],
        "meta": {"r": round(r, 4), "n": int(len(d)), "sampled": len(d) > 500},
    }


def _grouped_bar(df, dim, group_ms, score) -> dict | None:
    d = df[[dim["name"]] + [m["name"] for m in group_ms]].copy()
    d[dim["name"]] = d[dim["name"]].astype("string").fillna("(missing)")
    for m in group_ms:
        d[m["name"]] = pd.to_numeric(d[m["name"]], errors="coerce")
    agg = d.groupby(dim["name"])[[m["name"] for m in group_ms]].sum()
    agg = agg.loc[agg.sum(axis=1).sort_values(ascending=False).index].head(10)
    if len(agg) < 2:
        return None
    series = [{"key": f"m{i}", "label": m["label"], "column": m["name"]} for i, m in enumerate(group_ms)]
    data = [{"x": str(idx), **{f"m{i}": round_or_none(row[m["name"]]) for i, m in enumerate(group_ms)}}
            for idx, row in agg.iterrows()]
    return {
        "id": f"grouped_{dim['name']}_{'_'.join(m['name'] for m in group_ms)}",
        "type": "grouped_bar",
        "title": f"{' vs '.join(m['label'] for m in group_ms)} by {dim['label']}",
        "description": f"Totals of comparable measures for the top {len(agg)} {dim['label']} groups.",
        "reason": "Several comparable (same-unit, additive) measures across categories.",
        "score": score,
        "x": {"field": "x", "label": dim["label"], "column": dim["name"], "type": "category"},
        "y": [{"field": "value", "label": "Total", "column": None, "aggregation": "sum", "format": _fmt(group_ms[0])}],
        "series": series, "data": data, "meta": {},
    }


def _stacked_bar(df, d1, d2, m, score) -> dict | None:
    if not (2 <= d2["unique_count"] <= 6 and 2 <= d1["unique_count"] <= 12):
        return None
    cols = [d1["name"], d2["name"]] + ([m["name"]] if m else [])
    d = df[cols].copy().dropna(subset=[d1["name"], d2["name"]])
    d[d1["name"]] = d[d1["name"]].astype(str)
    d[d2["name"]] = d[d2["name"]].astype(str)
    if m:
        d[m["name"]] = pd.to_numeric(d[m["name"]], errors="coerce")
        pivot = d.pivot_table(index=d1["name"], columns=d2["name"], values=m["name"], aggfunc="sum", fill_value=0)
    else:
        pivot = d.pivot_table(index=d1["name"], columns=d2["name"], aggfunc="size", fill_value=0)
    if pivot.shape[0] < 2 or pivot.shape[1] < 2:
        return None
    pivot = pivot.loc[pivot.sum(axis=1).sort_values(ascending=False).index]
    series = [{"key": f"s{i}", "label": str(c)} for i, c in enumerate(pivot.columns)]
    data = [{"x": str(idx), **{f"s{i}": round_or_none(row[c]) for i, c in enumerate(pivot.columns)}} for idx, row in pivot.iterrows()]
    label = m["label"] if m else "Records"
    return {
        "id": f"stacked_{d1['name']}_{d2['name']}_{m['name'] if m else 'count'}",
        "type": "stacked_bar",
        "title": f"{label} by {d1['label']} and {d2['label']}",
        "description": f"Composition of {label} within each {d1['label']} by {d2['label']}.",
        "reason": "Two categorical dimensions with a measure that can be summed.",
        "score": score,
        "x": {"field": "x", "label": d1["label"], "column": d1["name"], "type": "category"},
        "y": [{"field": "value", "label": f"Total {label}" if m else "Records", "column": m["name"] if m else None,
               "aggregation": "sum" if m else "count", "format": _fmt(m)}],
        "series": series, "data": data, "meta": {"series_column": d2["name"]},
    }


def _histogram(df, m, score) -> dict | None:
    dist = S.distribution_analysis(df, m["name"])
    if len(dist["bins"]) < 3:
        return None
    return {
        "id": f"hist_{m['name']}",
        "type": "histogram",
        "title": f"Distribution of {m['label']}",
        "description": f"Frequency of {m['label']} values ({dist['shape']}).",
        "reason": "Shows the spread and skew of a numeric measure.",
        "score": score,
        "x": {"field": "x", "label": m["label"], "column": m["name"], "type": "category"},
        "y": [{"field": "value", "label": "Records", "column": None, "aggregation": "count", "format": "integer"}],
        "series": [],
        "data": [{"x": b["bin"], "value": b["count"]} for b in dist["bins"]],
        "meta": {"skewness": dist["skewness"], "shape": dist["shape"]},
    }


def recommend_charts(df: pd.DataFrame, profile: dict, correlation: dict | None = None, limit: int = MAX_CHARTS) -> list[dict]:
    ms = P.measures(profile)
    dims = P.dimensions(profile, max_card=50)
    dates = P.date_columns(profile)
    cands: list[dict | None] = []
    primary = ms[0] if ms else None

    if dates:
        d0 = dates[0]
        cands.append(_line(df, d0, primary, 100))
        if len(ms) > 1 and P.is_event_date(d0):
            cands.append(_line(df, d0, ms[1], 70))
        if primary:
            small = next((d for d in dims if 2 <= d["unique_count"] <= 6), None)
            if small:
                cands.append(_multi_line(df, d0, primary, small, 75))
    for i, dim in enumerate(dims[:3]):
        cands.append(_bar(df, dim, primary, 90 - i * 8))
    small_dims = [d for d in dims if 2 <= d["unique_count"] <= 6]
    if small_dims:
        cands.append(_donut(df, small_dims[0], primary if primary and P.is_additive(primary) else None, 72))
    if len(ms) >= 2:
        corr = correlation or S.correlation_analysis(df, profile)
        strong = [p for p in corr.get("top_pairs", []) if abs(p["r"]) >= 0.3]
        if strong:
            p = strong[0]
            cmap = P.column_map(profile)
            cands.append(_scatter(df, cmap[p["column_a"]], cmap[p["column_b"]], p["r"], 65 + abs(p["r"]) * 10))
    if dims:
        additive = [m for m in ms if P.is_additive(m)]
        for fmt in ("currency", "number", "integer"):
            group = [m for m in additive if _fmt(m) == fmt][:3]
            if len(group) >= 2:
                cands.append(_grouped_bar(df, dims[0], group, 68))
                break
    if len(dims) >= 2:
        d2 = next((d for d in dims[1:] if 2 <= d["unique_count"] <= 6), None)
        if d2:
            cands.append(_stacked_bar(df, dims[0], d2, primary if primary and P.is_additive(primary) else None, 60))
    if primary:
        cands.append(_histogram(df, primary, 55))
    if not ms and not dims and not dates:
        cat = P.columns_of(profile, "categorical")
        if cat:
            cands.append(_bar(df, cat[0], None, 50))

    charts, seen = [], set()
    for c in sorted([c for c in cands if c], key=lambda c: -c["score"]):
        if c["id"] in seen:
            continue
        seen.add(c["id"])
        c["score"] = round(float(c["score"]), 1)
        charts.append(c)
        if len(charts) >= limit:
            break
    return charts


def to_jsonable(charts: list[dict]) -> list[dict]:
    def conv(o):
        if isinstance(o, dict):
            return {k: conv(v) for k, v in o.items()}
        if isinstance(o, list):
            return [conv(v) for v in o]
        if isinstance(o, (np.generic, pd.Timestamp)):
            return to_native(o)
        return o

    return conv(charts)
