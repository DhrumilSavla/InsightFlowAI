"""Helpers shared by the analytics engines: safe arithmetic, time bucketing and dashboard filters."""

import math

import numpy as np
import pandas as pd

from app.core.exceptions import ValidationFailed

GRANULARITIES = {"hour": "h", "day": "D", "week": "W-MON", "month": "M", "quarter": "Q", "year": "Y"}
FILTER_OPS = {"eq", "neq", "in", "not_in", "gt", "gte", "lt", "lte", "between", "contains", "is_null", "not_null"}


def safe_div(num, den):
    """Division that returns None for zero/invalid denominators instead of inf/NaN."""
    try:
        num, den = float(num), float(den)
    except (TypeError, ValueError):
        return None
    if den == 0 or math.isnan(den) or math.isnan(num) or math.isinf(num) or math.isinf(den):
        return None
    return num / den


def pct_change(current, previous):
    if current is None or previous is None:
        return None
    r = safe_div(float(current) - float(previous), abs(float(previous)))
    return None if r is None else r * 100


def bucket(series: pd.Series, granularity: str) -> pd.Series:
    """Map datetimes to the start of their period (as Timestamps)."""
    if granularity not in GRANULARITIES:
        raise ValidationFailed(f"Unsupported granularity '{granularity}'.")
    s = pd.to_datetime(series, errors="coerce")
    if granularity == "hour":
        return s.dt.floor("h")
    if granularity == "day":
        return s.dt.normalize()
    if granularity == "week":
        return (s - pd.to_timedelta(s.dt.weekday, unit="D")).dt.normalize()
    return s.dt.to_period(GRANULARITIES[granularity]).dt.start_time


def period_label(ts: pd.Timestamp, granularity: str) -> str:
    if pd.isna(ts):
        return ""
    if granularity in ("hour",):
        return ts.strftime("%Y-%m-%d %H:00")
    if granularity in ("day", "week"):
        return ts.strftime("%Y-%m-%d")
    if granularity == "month":
        return ts.strftime("%Y-%m")
    if granularity == "quarter":
        return f"{ts.year}-Q{(ts.month - 1) // 3 + 1}"
    return str(ts.year)


def period_end(ts: pd.Timestamp, granularity: str) -> pd.Timestamp:
    offsets = {"hour": pd.Timedelta(hours=1), "day": pd.Timedelta(days=1), "week": pd.Timedelta(days=7),
               "month": pd.DateOffset(months=1), "quarter": pd.DateOffset(months=3), "year": pd.DateOffset(years=1)}
    return ts + offsets[granularity]


def apply_filters(df: pd.DataFrame, filters: list[dict] | None) -> pd.DataFrame:
    """Apply validated dashboard filters: [{"column", "op", "value"}]."""
    if not filters:
        return df
    mask = pd.Series(True, index=df.index)
    for f in filters:
        col, op, val = f.get("column"), f.get("op", "eq"), f.get("value")
        if col not in df.columns:
            raise ValidationFailed(f"Filter references unknown column '{col}'.", code="unknown_column")
        if op not in FILTER_OPS:
            raise ValidationFailed(f"Unsupported filter operator '{op}'.")
        s = df[col]
        is_dt = pd.api.types.is_datetime64_any_dtype(s)
        is_num = pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s)

        def conv(v):
            if v is None:
                return v
            if is_dt:
                return pd.to_datetime(v, errors="coerce")
            if is_num:
                try:
                    return float(v)
                except (TypeError, ValueError):
                    raise ValidationFailed(f"Filter value for '{col}' must be numeric.") from None
            return v

        if op == "is_null":
            m = s.isna()
        elif op == "not_null":
            m = s.notna()
        elif op in ("in", "not_in"):
            vals = val if isinstance(val, list) else [val]
            if is_num or is_dt:
                m = s.isin([conv(v) for v in vals])
            else:
                m = s.astype(str).isin([str(v) for v in vals])
            if op == "not_in":
                m = ~m
        elif op == "between":
            if not isinstance(val, (list, tuple)) or len(val) != 2:
                raise ValidationFailed("'between' filters need a [min, max] value.")
            lo, hi = conv(val[0]), conv(val[1])
            m = pd.Series(True, index=df.index)
            if lo is not None and not (isinstance(lo, float) and np.isnan(lo)):
                m &= s >= lo
            if hi is not None and not (isinstance(hi, float) and np.isnan(hi)):
                m &= s <= hi
        elif op == "contains":
            m = s.astype(str).str.contains(str(val), case=False, regex=False, na=False)
        else:
            v = conv(val)
            if not (is_num or is_dt) and op in ("eq", "neq"):
                cmp = s.astype(str) == str(val)
                m = cmp if op == "eq" else ~cmp
            else:
                m = {"eq": s == v, "neq": s != v, "gt": s > v, "gte": s >= v, "lt": s < v, "lte": s <= v}[op]
        mask &= m.fillna(False).astype(bool)
    return df.loc[mask]
