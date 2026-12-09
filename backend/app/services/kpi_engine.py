"""Rule-based, explainable KPI recommendation and calculation.

Every KPI carries its formula, required columns, a recommendation confidence and a status:
  * calculated  – definition is unambiguous and the inputs exist; value is computed deterministically.
  * suggested   – plausible but relies on a business assumption the user should confirm
                  (value may be a preview, or None when an input such as a threshold is missing).
  * unavailable – required data is missing/invalid (e.g. zero denominator, no observations).
Column semantics come from name hints, so the same rules work across sales, HR, marketing, inventory
and generic datasets without hardcoding any single domain.
"""

import pandas as pd

from app.services import data_profiler as P
from app.services.analytics_common import bucket, pct_change, period_end, period_label, safe_div
from app.utils.serialization import round_or_none

MAX_MEASURES = 4
P_NON_ADDITIVE = {"percentage", "score", "unit_price", "duration", "year", "reorder"}


def _fmt(col: dict | None, default: str = "number", agg: str = "sum") -> str:
    """Formatting hint for a KPI value. Averages of integer columns are not integers."""
    if col is None:
        return default
    h = set(col.get("semantic_hints", []))
    if "percentage" in h:
        mx = (col.get("numeric") or {}).get("max")
        return "ratio" if mx is not None and mx <= 1 else "percent"
    if "currency" in h and not h & {"score", "duration"}:
        return "currency"
    if agg in ("sum", "count") and (col.get("numeric") or {}).get("is_integer"):
        return "integer"
    return "number" if default == "integer" and agg not in ("sum", "count") else default


def _kpi(kpi_id, name, description, formula, required, value, fmt, confidence, *, status="calculated",
         category="summary", reason=None, assumptions=None, comparison=None, extra=None) -> dict:
    if status == "calculated" and value is None:
        status = "unavailable"
        reason = reason or "Insufficient valid data to calculate this KPI."
    k = {
        "id": kpi_id,
        "name": name,
        "description": description,
        "formula": formula,
        "required_columns": required,
        "value": round_or_none(value),
        "format": fmt,
        "confidence": round(confidence, 2),
        "status": status,
        "category": category,
        "reason": reason,
        "assumptions": assumptions or [],
        "comparison": comparison,
    }
    if extra:
        k.update(extra)
    return k


def _num(df: pd.DataFrame, col: str) -> pd.Series:
    return pd.to_numeric(df[col], errors="coerce").dropna()


def _first(cols: list[dict], hint: str, exclude: set[str] = frozenset()) -> dict | None:
    for c in cols:
        if hint in c.get("semantic_hints", []) and c["name"] not in exclude:
            return c
    return None


def _period_comparison(df: pd.DataFrame, date_col: dict, measure: dict | None) -> tuple[dict | None, str | None]:
    gran = date_col["datetime"]["recommended_granularity"]
    if gran == "hour":
        gran = "day"
    d = df[[date_col["name"]] + ([measure["name"]] if measure else [])].copy()
    d["_p"] = bucket(d[date_col["name"]], gran)
    d = d.dropna(subset=["_p"])
    if measure:
        d[measure["name"]] = pd.to_numeric(d[measure["name"]], errors="coerce")
        series = d.groupby("_p")[measure["name"]].sum(min_count=1)
    else:
        series = d.groupby("_p").size().astype(float)
    series = series.sort_index()
    if len(series) < 2:
        return None, "At least two periods of data are needed for a period comparison."
    max_date = pd.to_datetime(df[date_col["name"]], errors="coerce").max()
    last = series.index[-1]
    partial = bool(max_date < period_end(last, gran) - pd.Timedelta(days=1)) if gran not in ("day",) else False
    note = None
    if partial and len(series) >= 3:
        series = series.iloc[:-1]
        note = f"The latest {gran} appears incomplete, so the last two complete periods are compared."
    cur, prev = series.iloc[-1], series.iloc[-2]
    if pd.isna(cur) or pd.isna(prev):
        return None, "Missing values in the compared periods."
    return {
        "granularity": gran,
        "current_period": period_label(series.index[-1], gran),
        "previous_period": period_label(series.index[-2], gran),
        "current_value": round_or_none(cur),
        "previous_value": round_or_none(prev),
        "change_pct": round_or_none(pct_change(cur, prev), 2),
        "partial_latest_period": partial and note is None,
        "note": note,
    }, None


def recommend_kpis(df: pd.DataFrame, profile: dict) -> list[dict]:
    kpis: list[dict] = []
    n = len(df)
    numeric_cols = P.columns_of(profile, "numeric")
    ms = P.measures(profile)[:MAX_MEASURES]
    entity_cols = P.columns_of(profile, "identifier", "categorical")
    bool_cols = P.columns_of(profile, "boolean")

    # 1. Volume -------------------------------------------------------------------------------
    kpis.append(_kpi("total_records", "Total Records", "Number of rows in the dataset (after filters).",
                     "COUNT(*)", [], n, "integer", 1.0, category="volume"))

    # 2. Measure aggregates -------------------------------------------------------------------
    for rank, m in enumerate(ms):
        name, label = m["name"], m["label"]
        v = _num(df, name)
        if v.empty:
            kpis.append(_kpi(f"avg_{name}", f"Average {label}", f"Mean of {label}.", f"AVG({name})", [name],
                             None, _fmt(m), 0.5, reason="No valid numeric values."))
            continue
        fmt, avg_fmt = _fmt(m), _fmt(m, agg="mean")
        if P.is_additive(m):
            kpis.append(_kpi(f"sum_{name}", f"Total {label}", f"Sum of {label} across all records.",
                             f"SUM({name})", [name], v.sum(), fmt, 0.85, category="value"))
            if rank < 2:  # per-record averages only for the leading measures, to avoid KPI clutter
                kpis.append(_kpi(f"avg_{name}", f"Average {label} per Record", f"Mean {label} per row.",
                                 f"AVG({name})", [name], v.mean(), avg_fmt, 0.6, category="value"))
        else:
            kpis.append(_kpi(f"avg_{name}", f"Average {label}", f"Mean of {label}.", f"AVG({name})", [name],
                             v.mean(), avg_fmt, 0.75, category="value"))
            hints = set(m.get("semantic_hints", []))
            if not hints & P_NON_ADDITIVE:
                kpis.append(_kpi(
                    f"sum_{name}", f"Total {label}", f"Sum of {label}.", f"SUM({name})", [name], v.sum(), fmt, 0.4,
                    status="suggested", category="value",
                    reason=f"It is unclear whether {label} is additive; confirm that summing it is meaningful.",
                    assumptions=[f"{label} values can be added together."]))
        if rank == 0 and v.size >= 5 and abs(((m.get("numeric") or {}).get("skewness") or 0)) > 1:
            kpis.append(_kpi(f"median_{name}", f"Median {label}",
                             f"Middle value of {label}; robust to the skew/outliers in this column.",
                             f"MEDIAN({name})", [name], v.median(), avg_fmt, 0.65, category="value"))

    # 3. Distinct entities ----------------------------------------------------------------------
    used_entities = 0
    for hint, noun in (("order", "Orders"), ("customer", "Customers"), ("product", "Products"),
                       ("employee", "Employees"), ("campaign", "Campaigns"), ("region", "Regions")):
        c = _first(entity_cols, hint)
        if c is None or used_entities >= 4:
            continue
        nunique = int(df[c["name"]].nunique(dropna=True))
        kpis.append(_kpi(f"distinct_{c['name']}", f"Unique {noun}", f"Distinct values of {c['label']}.",
                         f"COUNT(DISTINCT {c['name']})", [c["name"]], nunique, "integer", 0.75, category="volume"))
        used_entities += 1

    # 4. Value per entity (e.g. average order value) --------------------------------------------
    primary_value = next((m for m in ms if P.is_additive(m) and "currency" in m.get("semantic_hints", [])), None)
    if primary_value is not None:
        is_revenue = "revenue" in primary_value.get("semantic_hints", [])
        for hint in ("order", "customer"):
            ent = _first(entity_cols, hint)
            if ent is None:
                continue
            if hint == "order":
                name = "Average Order Value" if is_revenue else f"Average {primary_value['label']} per Order"
            else:
                name = f"{primary_value['label']} per Customer"
            total = _num(df, primary_value["name"]).sum()
            count = df[ent["name"]].nunique(dropna=True)
            kpis.append(_kpi(f"per_{ent['name']}_{primary_value['name']}", name,
                             f"Total {primary_value['label']} divided by distinct {ent['label']}.",
                             f"SUM({primary_value['name']}) / COUNT(DISTINCT {ent['name']})",
                             [primary_value["name"], ent["name"]], safe_div(total, count), "currency", 0.7,
                             category="efficiency"))

    # 5. Ratio KPIs from paired measures --------------------------------------------------------
    def ratio(kid, title, desc, num_c, den_c, fmt, conf, scale=1.0, status="calculated", assumptions=None):
        num_s, den_s = _num(df, num_c["name"]).sum(), _num(df, den_c["name"]).sum()
        val = safe_div(num_s, den_s)
        reason = None
        if val is None:
            reason = f"Cannot divide by zero: total {den_c['label']} is 0."
        kpis.append(_kpi(kid, title, desc, f"SUM({num_c['name']}) / SUM({den_c['name']})" + (" × 100" if scale != 1 else ""),
                         [num_c["name"], den_c["name"]], None if val is None else val * scale, fmt, conf,
                         status=status if val is not None else "unavailable", category="rate", reason=reason,
                         assumptions=assumptions))

    conv, clicks, impr = _first(numeric_cols, "conversions"), _first(numeric_cols, "clicks"), _first(numeric_cols, "impressions")
    cost = _first(numeric_cols, "cost")
    revenue = _first(numeric_cols, "revenue")
    profit = _first(numeric_cols, "profit")
    if conv and clicks and conv["name"] != clicks["name"]:
        ratio("conversion_rate", "Conversion Rate", "Conversions as a share of clicks.", conv, clicks, "percent", 0.8, 100)
    if clicks and impr and clicks["name"] != impr["name"]:
        ratio("ctr", "Click-Through Rate", "Clicks as a share of impressions.", clicks, impr, "percent", 0.8, 100)
    if cost and conv and cost["name"] != conv["name"]:
        ratio("cost_per_conversion", "Cost per Conversion", "Spend divided by conversions (CPA).", cost, conv, "currency", 0.75)
    if revenue and cost and revenue["name"] != cost["name"] and _first(numeric_cols, "conversions") is not None:
        ratio("roas", "Return on Ad Spend", "Revenue generated per unit of spend.", revenue, cost, "number", 0.6,
              status="suggested", assumptions=[f"{revenue['label']} is attributable to {cost['label']}."])
    if profit and revenue and profit["name"] != revenue["name"]:
        ratio("profit_margin", "Profit Margin", "Profit as a share of revenue.", profit, revenue, "percent", 0.8, 100)
    elif revenue and cost and revenue["name"] != cost["name"] and not conv:
        est = _num(df, revenue["name"]).sum() - _num(df, cost["name"]).sum()
        kpis.append(_kpi("estimated_profit", "Estimated Profit", f"{revenue['label']} minus {cost['label']}.",
                         f"SUM({revenue['name']}) - SUM({cost['name']})", [revenue["name"], cost["name"]], est,
                         "currency", 0.5, status="suggested", category="value",
                         assumptions=[f"{cost['label']} represents all costs associated with {revenue['label']}."]))

    # 6. Boolean rates (attrition, churn, flags) ------------------------------------------------
    for b in bool_cols[:3]:
        s = df[b["name"]].dropna()
        if s.empty:
            continue
        truthy = s.astype(str).str.lower().isin(["true", "1", "1.0", "yes", "y", "t"])
        is_attr = "attrition" in b.get("semantic_hints", [])
        title = f"{b['label']} Rate"
        kpis.append(_kpi(f"rate_{b['name']}", title, f"Share of records where {b['label']} is true.",
                         f"COUNT({b['name']} = true) / COUNT({b['name']}) × 100", [b["name"]],
                         truthy.mean() * 100, "percent", 0.8 if is_attr else 0.55, category="rate"))

    # 7. Inventory thresholds -------------------------------------------------------------------
    stock = _first(numeric_cols, "stock")
    reorder = _first(numeric_cols, "reorder", exclude={stock["name"]} if stock else set())
    if stock and reorder:
        st, ro = pd.to_numeric(df[stock["name"]], errors="coerce"), pd.to_numeric(df[reorder["name"]], errors="coerce")
        valid = st.notna() & ro.notna()
        below = int((st[valid] <= ro[valid]).sum())
        kpis.append(_kpi("items_below_reorder", "Items at or Below Reorder Level",
                         f"Records where {stock['label']} ≤ {reorder['label']}.",
                         f"COUNT({stock['name']} <= {reorder['name']})", [stock["name"], reorder["name"]],
                         below if valid.any() else None, "integer", 0.8, category="risk"))
    elif stock:
        kpis.append(_kpi("items_below_reorder", "Items Below Reorder Level",
                         "Count of items whose stock is at or below a reorder threshold.",
                         f"COUNT({stock['name']} <= threshold)", [stock["name"]], None, "integer", 0.5,
                         status="suggested", category="risk",
                         reason="No reorder threshold column was found; a threshold must be defined to calculate this.",
                         assumptions=["A business-defined reorder threshold."]))

    # 8. Period-over-period comparison ----------------------------------------------------------
    dates = P.date_columns(profile)
    if dates:
        dcol = dates[0]
        measure = next((m for m in ms if P.is_additive(m) and P.is_time_additive(m)), None)
        if not P.is_event_date(dcol):
            measure = None  # e.g. hires per period, not salary summed by hire date
        comp, why = _period_comparison(df, dcol, measure)
        label = measure["label"] if measure else "Records"
        if comp:
            kpis.append(_kpi(
                f"period_{measure['name'] if measure else 'records'}",
                f"{label} — Latest {comp['granularity'].title()}",
                f"{label} in {comp['current_period']} compared with {comp['previous_period']}.",
                f"SUM({measure['name']}) per {comp['granularity']}" if measure else f"COUNT(*) per {comp['granularity']}",
                [dcol["name"]] + ([measure["name"]] if measure else []), comp["current_value"],
                _fmt(measure, "integer") if measure else "integer", 0.8, category="trend", comparison=comp))
        else:
            kpis.append(_kpi(f"period_{measure['name'] if measure else 'records'}", f"{label} Period Change",
                             "Change between the two most recent periods.", "—", [dcol["name"]], None, "percent",
                             0.5, reason=why, category="trend"))

    # De-duplicate ids (keep first) and order: calculated first, then by confidence.
    seen, out = set(), []
    for k in kpis:
        if k["id"] in seen:
            continue
        seen.add(k["id"])
        out.append(k)
    order = {"calculated": 0, "suggested": 1, "unavailable": 2}
    out.sort(key=lambda k: (order[k["status"]], -k["confidence"]))
    return out

