"""Statistical anomaly detection (IQR, Z-score, missing values, time-series changes).

Results are always labelled as *potential statistical anomalies*: unusual relative to the rest of
the data, not confirmed business problems or data errors.
"""

import numpy as np
import pandas as pd

from app.services import data_profiler as P
from app.services import statistical_engine as S
from app.utils.serialization import round_or_none, to_native

LABEL = "Potential statistical anomaly"
MAX_PER_COLUMN = 5
MAX_TOTAL = 40


def _record_reference(df: pd.DataFrame, idx, id_col: str | None) -> dict:
    ref = {"row_number": int(idx) + 2 if isinstance(idx, (int, np.integer)) else None}  # +2: header row + 1-based
    ref["row_index"] = to_native(idx)
    if id_col is not None:
        ref["identifier_column"] = id_col
        ref["identifier"] = to_native(df.at[idx, id_col])
    return ref


def outliers(df: pd.DataFrame, profile: dict) -> list[dict]:
    out = []
    ids = P.columns_of(profile, "identifier")
    id_col = ids[0]["name"] if ids else None
    for m in P.columns_of(profile, "numeric"):
        col = m["name"]
        v = pd.to_numeric(df[col], errors="coerce")
        valid = v.dropna()
        if valid.size < 8 or valid.nunique() < 4:
            continue
        q1, q3 = valid.quantile(0.25), valid.quantile(0.75)
        iqr = q3 - q1
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        far_lo, far_hi = q1 - 3 * iqr, q3 + 3 * iqr
        if valid.min() >= 0:  # don't describe a negative "typical range" for non-negative data
            lo, far_lo = max(lo, 0.0), max(far_lo, 0.0)
        mu, sd = valid.mean(), valid.std(ddof=0)
        z = (v - mu) / sd if sd else pd.Series(0.0, index=v.index)
        iqr_mask = ((v < lo) | (v > hi)) if iqr > 0 else pd.Series(False, index=v.index)
        z_mask = (z.abs() > 3) if valid.size >= 30 else pd.Series(False, index=v.index)
        mask = (iqr_mask | z_mask).fillna(False)
        if not mask.any():
            continue
        flagged = v[mask]
        # Most extreme first.
        order = (flagged - valid.median()).abs().sort_values(ascending=False).index
        total_flagged = int(mask.sum())
        # Many points outside the fences means a skewed/multi-modal column, not isolated anomalies.
        widespread = total_flagged / valid.size > 0.10
        for idx in order[:MAX_PER_COLUMN]:
            val = float(v.at[idx])
            methods = []
            if bool(iqr_mask.get(idx, False)):
                methods.append("IQR")
            if bool(z_mask.get(idx, False)):
                methods.append("Z-score")
            zval = float(z.at[idx]) if sd else 0.0
            beyond_far = val < far_lo or val > far_hi
            if beyond_far and abs(zval) > 4:
                severity = "high"
            elif (beyond_far or abs(zval) > 3) and not widespread:
                severity = "medium"
            else:
                severity = "low"
            direction = "above" if val > hi else "below"
            out.append({
                "type": "outlier",
                "label": LABEL,
                "column": col,
                "record_reference": _record_reference(df, idx, id_col),
                "observed_value": round_or_none(val),
                "expected_range": [round_or_none(lo), round_or_none(hi)],
                "method": " + ".join(methods),
                "z_score": round(zval, 2),
                "severity": severity,
                "explanation": (
                    f"{m['label']} = {round_or_none(val, 2)} is {direction} the typical range "
                    f"[{round_or_none(lo, 2)}, {round_or_none(hi, 2)}] (z = {zval:.1f}). "
                    f"{total_flagged} value(s) in this column fall outside the range"
                    + (" — so many that the column is likely skewed or has distinct groups (e.g. product tiers). "
                       if widespread else ". ")
                    + "This may be a valid extreme value; verify before treating it as an error."
                ),
            })
    return out


def missing_value_anomalies(profile: dict) -> list[dict]:
    out = []
    for c in profile["columns"]:
        pct = c["missing_pct"]
        if pct < 20:
            continue
        out.append({
            "type": "missing_values",
            "label": LABEL,
            "column": c["name"],
            "record_reference": None,
            "observed_value": c["missing_count"],
            "expected_range": None,
            "method": "Missing-value analysis",
            "severity": "high" if pct >= 50 else "medium",
            "explanation": f"{pct}% of values in {c['label']} are missing ({c['missing_count']} rows), "
                           "which can bias totals and averages that use this column.",
        })
    return out


def time_series_anomalies(df: pd.DataFrame, profile: dict) -> list[dict]:
    dates = P.date_columns(profile)
    if not dates:
        return []
    ms = P.measures(profile)
    dcol = dates[0]
    gran = dcol["datetime"]["recommended_granularity"]
    out = []
    targets = [P.time_measure(m, dcol) for m in ms[:2]] or [(None, "count")]
    targets = list({(m["name"] if m else None): (m, a) for m, a in targets}.values())
    for m, agg in targets:
        ts = S.time_series(df, dcol["name"], m["name"] if m else None, gran, agg)
        pts = [p for p in ts["points"] if p["value"] is not None]
        if len(pts) < 6:
            continue
        changes = np.array([p["change_pct"] for p in pts[1:] if p["change_pct"] is not None], dtype=float)
        if changes.size < 5:
            continue
        med = float(np.median(changes))
        mad = float(np.median(np.abs(changes - med))) or 1e-9
        label = m["label"] if m else "Record count"
        for p in pts[1:]:
            ch = p["change_pct"]
            if ch is None:
                continue
            robust_z = 0.6745 * (ch - med) / mad
            if abs(robust_z) >= 3.5 and abs(ch) >= 25:
                out.append({
                    "type": "time_series_change",
                    "label": LABEL,
                    "column": m["name"] if m else dcol["name"],
                    "record_reference": {"period": p["period"], "date_column": dcol["name"], "granularity": gran},
                    "observed_value": p["value"],
                    "expected_range": None,
                    "method": "Period-over-period change (robust z-score)",
                    "change_pct": ch,
                    "severity": "high" if abs(robust_z) >= 6 else "medium",
                    "explanation": f"{label} changed by {ch:+.1f}% in {p['period']} versus the previous {gran}, "
                                   f"which is unusual compared with typical period changes (median {med:+.1f}%). "
                                   "Check for seasonality, one-off events, or incomplete data in that period.",
                })
    return out


def detect_anomalies(df: pd.DataFrame, profile: dict) -> dict:
    items = outliers(df, profile) + time_series_anomalies(df, profile) + missing_value_anomalies(profile)
    rank = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda a: rank[a["severity"]])
    for i, a in enumerate(items):
        a["id"] = f"anom_{i + 1}"
    counts = {s: sum(1 for a in items if a["severity"] == s) for s in ("high", "medium", "low")}
    return {
        "items": items[:MAX_TOTAL],
        "total_detected": len(items),
        "by_severity": counts,
        "methods": ["IQR (1.5×)", "Z-score (|z| > 3, n ≥ 30)", "Missing-value analysis (≥ 20%)",
                    "Time-series change (robust z ≥ 3.5)"],
        "disclaimer": "These are potential statistical anomalies, not confirmed business problems or data errors.",
    }
