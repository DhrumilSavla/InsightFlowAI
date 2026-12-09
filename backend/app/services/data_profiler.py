"""Dataset profiling: column type detection, data-quality metrics and per-type summaries.

Detected types: numeric | categorical | datetime | boolean | identifier | text.
"""

import re

import numpy as np
import pandas as pd

from app.utils.semantics import has_hint, humanize, semantic_hints
from app.utils.frames import is_text
from app.utils.serialization import round_or_none, to_native

PROFILE_VERSION = 1
_ID_NAME = re.compile(r"(^|[_\s-])(id|uuid|guid|key|code|sku|no|num|number|ref)$|^id[_\s-]|_id$", re.I)


def _is_year_like(s: pd.Series, name: str) -> bool:
    if not pd.api.types.is_integer_dtype(s) and not (pd.api.types.is_float_dtype(s) and (s.dropna() % 1 == 0).all()):
        return False
    non_null = s.dropna()
    return (
        not non_null.empty
        and "year" in semantic_hints(name)
        and non_null.between(1900, 2100).all()
    )


def detect_type(s: pd.Series, name: str) -> str:
    n = int(s.notna().sum())
    if pd.api.types.is_bool_dtype(s):
        return "boolean"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "datetime"
    nunique = int(s.nunique(dropna=True))
    if pd.api.types.is_numeric_dtype(s):
        if n > 0 and nunique == 2 and set(pd.unique(s.dropna())) == {0, 1}:
            return "boolean"
        if _is_year_like(s, name):
            return "categorical"
        is_int = pd.api.types.is_integer_dtype(s) or (n > 0 and bool((s.dropna() % 1 == 0).all()))
        if is_int and n >= 10 and nunique == n:
            if _ID_NAME.search(name):
                return "identifier"
            # A consecutive integer sequence (row numbers / auto-increment keys) is not a measure.
            if n >= 20 and bool(np.all(np.diff(np.sort(s.dropna().to_numpy())) == 1)):
                return "identifier"
        return "numeric"
    # text-like
    if n == 0:
        return "categorical"
    str_vals = s.dropna().astype(str)
    avg_len = float(str_vals.str.len().mean())
    numeric_like = pd.to_numeric(str_vals.str.replace(r"[,$€£₹¥%\s()]", "", regex=True), errors="coerce").notna().mean()
    if numeric_like >= 0.9 and not _ID_NAME.search(name):
        return "categorical"  # numbers stored as text; profile flags it and cleaning offers conversion
    if n >= 10 and nunique / n >= 0.95:
        # Almost every value is distinct: an identifier/label (or free text if long), not a grouping dimension.
        return "text" if avg_len > 40 and not _ID_NAME.search(name) else "identifier"
    if avg_len > 60:
        return "text"
    return "categorical"


def _granularity(span_days: float) -> str:
    if span_days <= 3:
        return "hour"
    if span_days <= 62:
        return "day"
    if span_days <= 366:
        return "week" if span_days <= 120 else "month"
    if span_days <= 365 * 5:
        return "month"
    if span_days <= 365 * 15:
        return "quarter"
    return "year"


def _native_granularity(s: pd.Series) -> str | None:
    uniq = pd.Series(s.dropna().unique()).sort_values()
    if len(uniq) < 3:
        return None
    diffs = uniq.diff().dropna().dt.total_seconds()
    med = float(diffs.median())
    if med < 3600:
        return "sub-hourly"
    if med < 86400:
        return "hourly"
    if med < 86400 * 6:
        return "daily"
    if med < 86400 * 25:
        return "weekly"
    if med < 86400 * 80:
        return "monthly"
    if med < 86400 * 300:
        return "quarterly"
    return "yearly"


def profile_column(s: pd.Series, name: str, row_count: int, forced_type: str | None = None) -> dict:
    missing = int(s.isna().sum())
    non_null = row_count - missing
    nunique = int(s.nunique(dropna=True))
    dtype = forced_type or detect_type(s, name)
    col: dict = {
        "name": name,
        "label": humanize(name),
        "dtype": str(s.dtype),
        "detected_type": dtype,
        "missing_count": missing,
        "missing_pct": round(missing / row_count * 100, 2) if row_count else 0.0,
        "unique_count": nunique,
        "unique_pct": round(nunique / non_null * 100, 2) if non_null else 0.0,
        "semantic_hints": semantic_hints(name),
        "sample_values": [to_native(v) for v in s.dropna().unique()[:5]],
        "warnings": [],
    }
    if col["missing_pct"] >= 50:
        col["warnings"].append(f"{col['missing_pct']}% of values are missing.")
    elif col["missing_pct"] >= 10:
        col["warnings"].append(f"{col['missing_pct']}% of values are missing.")
    if nunique == 1 and non_null > 1:
        col["warnings"].append("Column has a single constant value.")

    if dtype == "numeric":
        v = pd.to_numeric(s, errors="coerce").dropna().astype(float)
        if len(v):
            q1, q3 = float(v.quantile(0.25)), float(v.quantile(0.75))
            col["numeric"] = {
                "count": int(v.size),
                "mean": round_or_none(v.mean()),
                "median": round_or_none(v.median()),
                "min": round_or_none(v.min()),
                "max": round_or_none(v.max()),
                "std": round_or_none(v.std(ddof=1)) if v.size > 1 else None,
                "variance": round_or_none(v.var(ddof=1)) if v.size > 1 else None,
                "q1": round_or_none(q1),
                "q3": round_or_none(q3),
                "iqr": round_or_none(q3 - q1),
                "sum": round_or_none(v.sum()),
                "skewness": round_or_none(v.skew()) if v.size > 2 else None,
                "kurtosis": round_or_none(v.kurt()) if v.size > 3 else None,
                "zeros": int((v == 0).sum()),
                "negatives": int((v < 0).sum()),
                "is_integer": bool((v % 1 == 0).all()),
            }
    elif dtype in ("categorical", "boolean", "identifier", "text"):
        vc = s.dropna().astype(str).value_counts()
        top = vc.head(10)
        col["categorical"] = {
            "category_count": nunique,
            "top_values": [
                {"value": str(k), "count": int(c), "pct": round(c / non_null * 100, 2) if non_null else 0.0}
                for k, c in top.items()
            ],
            "other_count": int(vc.iloc[10:].sum()) if len(vc) > 10 else 0,
        }
        if dtype == "categorical" and nunique > 1:
            # Inconsistent categories: values equal after case/whitespace normalisation.
            norm = vc.index.to_series().str.strip().str.lower()
            dup_groups = norm[norm.duplicated(keep=False)]
            if not dup_groups.empty:
                col["warnings"].append("Some categories differ only by case or spacing (inconsistent categories).")
                col["inconsistent_categories"] = sorted(dup_groups.index.tolist())[:20]
        if dtype == "boolean":
            b = s.dropna()
            truthy = b.astype(str).str.lower().isin(["true", "1", "1.0", "yes", "y", "t"])
            col["boolean"] = {"true_count": int(truthy.sum()), "false_count": int((~truthy).sum()),
                              "true_pct": round(float(truthy.mean()) * 100, 2) if len(b) else None}
        if dtype in ("categorical", "text", "identifier") and is_text(s):
            numeric_like = s.dropna().astype(str).str.replace(r"[,$€£₹¥%\s]", "", regex=True)
            share = pd.to_numeric(numeric_like, errors="coerce").notna().mean() if len(numeric_like) else 0
            if share >= 0.9:
                col["warnings"].append("Values look numeric but are stored as text (e.g. currency symbols or separators).")
                col["numeric_like_text"] = True
    elif dtype == "datetime":
        d = pd.to_datetime(s, errors="coerce").dropna()
        if len(d):
            span = (d.max() - d.min()).total_seconds() / 86400
            col["datetime"] = {
                "min": to_native(d.min()),
                "max": to_native(d.max()),
                "span_days": round(span, 2),
                "unique_dates": int(d.dt.normalize().nunique()),
                "native_granularity": _native_granularity(d),
                "recommended_granularity": _granularity(span),
            }
    return col


def profile_dataframe(df: pd.DataFrame, type_overrides: dict[str, str] | None = None) -> dict:
    """Profile a frame. `type_overrides` pins detected types (used when re-profiling filtered subsets
    so a column keeps the role it has in the full dataset)."""
    row_count, column_count = int(df.shape[0]), int(df.shape[1])
    overrides = type_overrides or {}
    columns = [profile_column(df[c], str(c), row_count, overrides.get(str(c))) for c in df.columns]
    total_cells = row_count * column_count
    missing_total = int(df.isna().sum().sum())
    try:
        duplicate_rows = int(df.duplicated().sum())
    except TypeError:  # unhashable values
        duplicate_rows = int(df.astype(str).duplicated().sum())

    warnings: list[str] = []
    if duplicate_rows:
        warnings.append(f"{duplicate_rows} duplicate row(s) detected.")
    high_missing = [c["name"] for c in columns if c["missing_pct"] >= 20]
    if high_missing:
        warnings.append(f"High missing values (≥20%) in: {', '.join(high_missing[:8])}.")
    if row_count < 30:
        warnings.append("Small dataset (<30 rows): statistical results may be unreliable.")

    by_type: dict[str, list[str]] = {}
    for c in columns:
        by_type.setdefault(c["detected_type"], []).append(c["name"])

    completeness = (1 - missing_total / total_cells) * 100 if total_cells else 100.0
    uniqueness = (1 - duplicate_rows / row_count) * 100 if row_count else 100.0
    return {
        "profile_version": PROFILE_VERSION,
        "row_count": row_count,
        "column_count": column_count,
        "missing_total": missing_total,
        "missing_pct": round(missing_total / total_cells * 100, 2) if total_cells else 0.0,
        "duplicate_rows": duplicate_rows,
        "duplicate_pct": round(duplicate_rows / row_count * 100, 2) if row_count else 0.0,
        "memory_bytes": int(df.memory_usage(deep=True).sum()),
        "quality_score": round(0.7 * completeness + 0.3 * uniqueness, 1),
        "columns_by_type": by_type,
        "columns": columns,
        "warnings": warnings,
    }


# ----------------------------------------------------------------------------- helpers used by engines

def columns_of(profile: dict, *types: str) -> list[dict]:
    return [c for c in profile["columns"] if c["detected_type"] in types]


def column_map(profile: dict) -> dict[str, dict]:
    return {c["name"]: c for c in profile["columns"]}


def measures(profile: dict) -> list[dict]:
    """Numeric measure columns ranked by business relevance (hints) then variability."""
    cols = columns_of(profile, "numeric")

    def rank(c: dict) -> tuple:
        h = c.get("semantic_hints", [])
        score = 0
        for hint, w in (("revenue", 6), ("profit", 5), ("currency", 4), ("cost", 3), ("conversions", 3),
                        ("quantity", 2), ("salary", 3), ("stock", 2)):
            if hint in h:
                score += w
        if c["missing_pct"] > 50:
            score -= 5
        std = (c.get("numeric") or {}).get("std") or 0
        return (-score, -(1 if std else 0), c["name"])

    return sorted(cols, key=rank)


def dimensions(profile: dict, max_card: int = 50) -> list[dict]:
    """Categorical/boolean columns usable for grouping, ranked by usefulness."""
    cols = [c for c in columns_of(profile, "categorical", "boolean") if 2 <= c["unique_count"] <= max_card]

    def rank(c: dict) -> tuple:
        h = c.get("semantic_hints", [])
        score = sum(1 for k in ("category", "region", "product", "department", "campaign", "customer") if k in h)
        # Prefer mid-cardinality dimensions (3–15 groups read best).
        card_penalty = 0 if 3 <= c["unique_count"] <= 15 else 1
        return (card_penalty, -score, c["missing_pct"], c["name"])

    return sorted(cols, key=rank)


def date_columns(profile: dict) -> list[dict]:
    cols = [c for c in columns_of(profile, "datetime") if c.get("datetime") and c["datetime"]["unique_dates"] >= 2]
    return sorted(cols, key=lambda c: (c["missing_pct"], -c["datetime"]["unique_dates"]))


_ATTRIBUTE_DATE_TOKENS = {"hire", "hired", "birth", "dob", "joined", "join", "joining", "start", "onboarded",
                          "founded", "opened", "registered", "registration", "signup", "enrolled", "restocked"}


def is_event_date(col: dict) -> bool:
    """True when a date marks an event/transaction (orders, sales) rather than an attribute of an
    entity (hire date, birth date). Summing measures over attribute dates is rarely meaningful, so
    engines count records over such dates instead."""
    from app.utils.semantics import tokens

    return not (set(tokens(col["name"])) & _ATTRIBUTE_DATE_TOKENS)


def is_time_additive(col: dict | None) -> bool:
    """Level/snapshot measures (stock on hand, balances) can be summed across items but not across time."""
    if col is None:
        return True
    from app.utils.semantics import tokens

    return not ("stock" in col.get("semantic_hints", []) or set(tokens(col["name"])) & {"balance", "level", "headcount"})


def time_measure(col: dict | None, date_col: dict) -> tuple[dict | None, str]:
    """Pick the (measure, aggregation) to plot over a date column."""
    if col is None or not is_event_date(date_col):
        return None, "count"
    if not is_additive(col) or not is_time_additive(col):
        return col, "mean"
    return col, "sum"


def is_additive(col: dict) -> bool:
    hints = set(col.get("semantic_hints", []))
    if hints & {"percentage", "score", "unit_price", "year", "reorder"}:
        return False
    if "duration" in hints and not hints & {"currency", "quantity"}:
        return False
    return bool(hints & {"currency", "quantity"})


def has_semantic(col: dict, hint: str) -> bool:
    return has_hint(col, hint)
