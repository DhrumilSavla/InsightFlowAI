"""Convert pandas/numpy values into JSON-safe Python values."""

import math
from datetime import date, datetime

import numpy as np
import pandas as pd


def to_native(value):
    """Return a JSON-serialisable representation of a scalar (NaN/inf -> None)."""
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        if pd.isna(value):
            return None
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, pd.Period):
        return str(value)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating, float)):
        f = float(value)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(value, pd.Timedelta):
        return None if pd.isna(value) else str(value)
    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(value, (list, tuple)):
        return [to_native(v) for v in value]
    if isinstance(value, dict):
        return {str(k): to_native(v) for k, v in value.items()}
    if isinstance(value, (str, int)):
        return value
    return str(value)


def deep_native(obj):
    """Recursively convert containers of pandas/numpy values."""
    if isinstance(obj, dict):
        return {str(k): deep_native(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [deep_native(v) for v in obj]
    return to_native(obj)


def round_or_none(value, digits: int = 4):
    v = to_native(value)
    if isinstance(v, float):
        return round(v, digits)
    return v


def df_to_records(df: pd.DataFrame, limit: int | None = None) -> list[dict]:
    if limit is not None:
        df = df.head(limit)
    return [{str(k): to_native(v) for k, v in row.items()} for row in df.to_dict(orient="records")]
