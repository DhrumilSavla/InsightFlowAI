"""User-selected cleaning operations applied to a copy of the data (never the original upload).

Each operation is a dict {"op": <name>, ...params}. Operations are validated up front, applied in
order, and each one reports what it changed so a cleaning history can be stored.
"""

import re

import numpy as np
import pandas as pd

from app.core.exceptions import ValidationFailed
from app.utils.frames import is_text
from app.utils.serialization import to_native

FILL_STRATEGIES = {"mean", "median", "mode", "constant", "ffill", "bfill", "zero"}
CONVERT_TARGETS = {"numeric", "datetime", "string", "boolean", "category"}
OUTLIER_ACTIONS = {"flag", "remove", "cap"}
_CURRENCY_CHARS = re.compile(r"[,$€£₹¥%\s]")
_TRUE = {"true", "yes", "y", "t", "1", "1.0"}
_FALSE = {"false", "no", "n", "f", "0", "0.0"}


def _require_columns(df: pd.DataFrame, cols, op: str) -> list[str]:
    if cols is None:
        return list(df.columns)
    if isinstance(cols, str):
        cols = [cols]
    missing = [c for c in cols if c not in df.columns]
    if missing:
        raise ValidationFailed(f"Operation '{op}': unknown column(s): {', '.join(map(str, missing))}.", code="unknown_column")
    return list(cols)


def _to_numeric(s: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(s):
        return s
    txt = s.astype("string")
    negative_paren = txt.str.match(r"^\s*\(.*\)\s*$").fillna(False)
    cleaned = txt.str.replace(_CURRENCY_CHARS, "", regex=True).str.replace(r"[()]", "", regex=True)
    out = pd.to_numeric(cleaned, errors="coerce")
    out[negative_paren] = -out[negative_paren]
    return out.astype(float)


def _snake(name: str) -> str:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    s = re.sub(r"[^0-9a-zA-Z]+", "_", s).strip("_").lower()
    return s or "column"


# ----------------------------------------------------------------------------- operations

def op_drop_duplicates(df, p):
    subset = _require_columns(df, p.get("columns"), "drop_duplicates") if p.get("columns") else None
    before = len(df)
    df = df.drop_duplicates(subset=subset, keep=p.get("keep", "first")).reset_index(drop=True)
    return df, {"rows_removed": before - len(df)}


def op_fill_missing(df, p):
    strategy = p.get("strategy", "median")
    if strategy not in FILL_STRATEGIES:
        raise ValidationFailed(f"fill_missing: strategy must be one of {sorted(FILL_STRATEGIES)}.")
    cols = _require_columns(df, p.get("columns"), "fill_missing")
    filled: dict[str, int] = {}
    for c in cols:
        n_missing = int(df[c].isna().sum())
        if not n_missing:
            continue
        s = df[c]
        if strategy in ("mean", "median"):
            if not pd.api.types.is_numeric_dtype(s) or pd.api.types.is_bool_dtype(s):
                continue  # silently skip non-numeric columns for numeric strategies
            value = s.mean() if strategy == "mean" else s.median()
            df[c] = s.fillna(value)
        elif strategy == "zero":
            if not pd.api.types.is_numeric_dtype(s):
                continue
            df[c] = s.fillna(0)
        elif strategy == "mode":
            mode = s.mode(dropna=True)
            if mode.empty:
                continue
            df[c] = s.fillna(mode.iloc[0])
        elif strategy == "constant":
            if "value" not in p:
                raise ValidationFailed("fill_missing: 'value' is required for the constant strategy.")
            value = p["value"]
            if pd.api.types.is_numeric_dtype(s) and not isinstance(value, (int, float)):
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    raise ValidationFailed(f"fill_missing: value must be numeric for column '{c}'.") from None
            df[c] = s.fillna(value)
        elif strategy == "ffill":
            df[c] = s.ffill()
        elif strategy == "bfill":
            df[c] = s.bfill()
        filled[c] = n_missing - int(df[c].isna().sum())
    return df, {"values_filled": filled, "strategy": strategy}


def op_drop_missing_rows(df, p):
    cols = _require_columns(df, p.get("columns"), "drop_missing_rows") if p.get("columns") else None
    how = p.get("how", "any")
    if how not in ("any", "all"):
        raise ValidationFailed("drop_missing_rows: how must be 'any' or 'all'.")
    before = len(df)
    df = df.dropna(subset=cols, how=how).reset_index(drop=True)
    return df, {"rows_removed": before - len(df)}


def op_drop_columns(df, p):
    cols = _require_columns(df, p.get("columns") or [], "drop_columns")
    if len(cols) >= df.shape[1]:
        raise ValidationFailed("drop_columns: at least one column must remain.")
    return df.drop(columns=cols), {"columns_removed": cols}


def op_convert_type(df, p):
    col = _require_columns(df, p.get("column"), "convert_type")[0]
    to = p.get("to")
    if to not in CONVERT_TARGETS:
        raise ValidationFailed(f"convert_type: 'to' must be one of {sorted(CONVERT_TARGETS)}.")
    s = df[col]
    before_missing = int(s.isna().sum())
    if to == "numeric":
        out = _to_numeric(s)
    elif to == "datetime":
        out = pd.to_datetime(s, errors="coerce", format=p.get("format") or "mixed", dayfirst=bool(p.get("dayfirst", False)))
    elif to == "string":
        out = s.map(lambda v: None if pd.isna(v) else str(v))
    elif to == "boolean":
        def _b(v):
            if pd.isna(v):
                return None
            t = str(v).strip().lower()
            return True if t in _TRUE else False if t in _FALSE else None
        out = s.map(_b).astype("boolean")
    else:
        out = s.astype("string")
    df[col] = out
    failed = int(out.isna().sum()) - before_missing
    return df, {"column": col, "to": to, "values_failed_to_convert": max(failed, 0)}


def op_parse_dates(df, p):
    cols = _require_columns(df, p.get("columns"), "parse_dates")
    result = {}
    for c in cols:
        before = int(df[c].isna().sum())
        df[c] = pd.to_datetime(df[c], errors="coerce", format=p.get("format") or "mixed", dayfirst=bool(p.get("dayfirst", False)))
        result[c] = max(int(df[c].isna().sum()) - before, 0)
    return df, {"values_failed_to_parse": result}


def op_normalize_column_names(df, p):
    mapping, seen = {}, set()
    for c in df.columns:
        new = _snake(c)
        base, i = new, 2
        while new in seen:
            new, i = f"{base}_{i}", i + 1
        seen.add(new)
        mapping[c] = new
    return df.rename(columns=mapping), {"renamed": {k: v for k, v in mapping.items() if k != v}}


def op_rename_column(df, p):
    col = _require_columns(df, p.get("column"), "rename_column")[0]
    new = str(p.get("new_name", "")).strip()[:120]
    if not new:
        raise ValidationFailed("rename_column: new_name is required.")
    if new in df.columns and new != col:
        raise ValidationFailed(f"rename_column: a column named '{new}' already exists.")
    return df.rename(columns={col: new}), {"renamed": {col: new}}


def op_trim_whitespace(df, p):
    cols = _require_columns(df, p.get("columns"), "trim_whitespace")
    changed = 0
    for c in cols:
        if is_text(df[c]):
            before = df[c].copy()
            df[c] = df[c].map(lambda v: re.sub(r"\s+", " ", v).strip() if isinstance(v, str) else v)
            changed += int((before.fillna("\0") != df[c].fillna("\0")).sum())
    return df, {"cells_changed": changed}


def op_standardize_categories(df, p):
    cols = _require_columns(df, p.get("columns"), "standardize_categories")
    case = p.get("case", "title")
    if case not in ("lower", "upper", "title", "none"):
        raise ValidationFailed("standardize_categories: case must be lower, upper, title or none.")
    mapping = {str(k): v for k, v in (p.get("mapping") or {}).items()}
    changed: dict[str, int] = {}
    for c in cols:
        if not is_text(df[c]):
            continue
        before = df[c].copy()

        def _fix(v):
            if not isinstance(v, str):
                return v
            t = re.sub(r"\s+", " ", v).strip()
            if t in mapping:
                return mapping[t]
            return {"lower": t.lower(), "upper": t.upper(), "title": t.title(), "none": t}[case]

        df[c] = df[c].map(_fix)
        changed[c] = int((before.fillna("\0") != df[c].fillna("\0")).sum())
    return df, {"cells_changed": changed}


def outlier_bounds(s: pd.Series, method: str, threshold: float | None):
    v = s.dropna().astype(float)
    if method == "iqr":
        k = threshold or 1.5
        q1, q3 = v.quantile(0.25), v.quantile(0.75)
        iqr = q3 - q1
        return q1 - k * iqr, q3 + k * iqr
    k = threshold or 3.0
    mu, sd = v.mean(), v.std(ddof=0)
    if not sd or np.isnan(sd):
        return -np.inf, np.inf
    return mu - k * sd, mu + k * sd


def op_handle_outliers(df, p):
    col = _require_columns(df, p.get("column"), "handle_outliers")[0]
    if not pd.api.types.is_numeric_dtype(df[col]) or pd.api.types.is_bool_dtype(df[col]):
        raise ValidationFailed(f"handle_outliers: column '{col}' is not numeric.")
    method = p.get("method", "iqr")
    if method not in ("iqr", "zscore"):
        raise ValidationFailed("handle_outliers: method must be 'iqr' or 'zscore'.")
    action = p.get("action", "flag")
    if action not in OUTLIER_ACTIONS:
        raise ValidationFailed(f"handle_outliers: action must be one of {sorted(OUTLIER_ACTIONS)}.")
    lo, hi = outlier_bounds(df[col], method, p.get("threshold"))
    mask = (df[col] < lo) | (df[col] > hi)
    n = int(mask.sum())
    if action == "flag":
        flag_col = f"{col}_is_outlier"
        df[flag_col] = mask
    elif action == "remove":
        df = df.loc[~mask].reset_index(drop=True)
    else:
        df[col] = df[col].clip(lower=lo, upper=hi)
    return df, {"column": col, "method": method, "action": action, "outliers": n,
                "lower_bound": to_native(lo), "upper_bound": to_native(hi)}


OPERATIONS = {
    "drop_duplicates": op_drop_duplicates,
    "fill_missing": op_fill_missing,
    "drop_missing_rows": op_drop_missing_rows,
    "drop_columns": op_drop_columns,
    "convert_type": op_convert_type,
    "parse_dates": op_parse_dates,
    "normalize_column_names": op_normalize_column_names,
    "rename_column": op_rename_column,
    "trim_whitespace": op_trim_whitespace,
    "standardize_categories": op_standardize_categories,
    "handle_outliers": op_handle_outliers,
}


def apply_operations(df: pd.DataFrame, operations: list[dict]) -> tuple[pd.DataFrame, dict]:
    if not operations:
        raise ValidationFailed("Select at least one cleaning operation.")
    for o in operations:
        if o.get("op") not in OPERATIONS:
            raise ValidationFailed(f"Unknown cleaning operation '{o.get('op')}'.", code="unknown_operation")
    rows_before, cols_before = df.shape
    steps = []
    work = df.copy()
    for o in operations:
        params = {k: v for k, v in o.items() if k != "op"}
        r_before = len(work)
        work, detail = OPERATIONS[o["op"]](work, params)
        steps.append({"op": o["op"], "params": params, "rows_before": r_before, "rows_after": len(work), "result": detail})
    summary = {
        "rows_before": int(rows_before), "rows_after": int(work.shape[0]),
        "columns_before": int(cols_before), "columns_after": int(work.shape[1]),
        "steps": steps,
    }
    return work, summary


def suggest_operations(profile: dict) -> list[dict]:
    """Recommend (never auto-apply) cleaning operations based on the profile."""
    out: list[dict] = []
    if profile.get("duplicate_rows"):
        out.append({"op": "drop_duplicates", "reason": f"{profile['duplicate_rows']} duplicate rows found.",
                    "operation": {"op": "drop_duplicates"}})
    for c in profile["columns"]:
        name, t = c["name"], c["detected_type"]
        if c.get("numeric_like_text"):
            out.append({"op": "convert_type", "column": name, "reason": f"'{name}' looks numeric but is stored as text.",
                        "operation": {"op": "convert_type", "column": name, "to": "numeric"}})
        if c.get("inconsistent_categories"):
            out.append({"op": "standardize_categories", "column": name,
                        "reason": f"'{name}' has categories differing only by case/spacing.",
                        "operation": {"op": "standardize_categories", "columns": [name], "case": "title"}})
        if 0 < c["missing_pct"] < 50:
            if t == "numeric":
                op = {"op": "fill_missing", "columns": [name], "strategy": "median"}
            elif t in ("categorical", "boolean"):
                op = {"op": "fill_missing", "columns": [name], "strategy": "mode"}
            else:
                op = {"op": "drop_missing_rows", "columns": [name]}
            out.append({"op": op["op"], "column": name, "reason": f"{c['missing_pct']}% missing in '{name}'.", "operation": op})
        elif c["missing_pct"] >= 50:
            out.append({"op": "drop_columns", "column": name, "reason": f"'{name}' is {c['missing_pct']}% empty.",
                        "operation": {"op": "drop_columns", "columns": [name]}})
        num = c.get("numeric")
        if t == "numeric" and num and num.get("iqr"):
            lo, hi = num["q1"] - 1.5 * num["iqr"], num["q3"] + 1.5 * num["iqr"]
            if num["min"] < lo or num["max"] > hi:
                out.append({"op": "handle_outliers", "column": name,
                            "reason": f"'{name}' has values outside the IQR fences. They may be valid — review before removing.",
                            "operation": {"op": "handle_outliers", "column": name, "method": "iqr", "action": "flag"}})
    return out
