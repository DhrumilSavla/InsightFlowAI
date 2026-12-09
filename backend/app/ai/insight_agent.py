"""LLM insight workflow: build compact evidence -> call model -> validate schema -> ground numbers.

Steps mirror the documented AI workflow (profile summary, KPI/chart evidence, anomalies -> LLM ->
structured validation). The model only *interprets*; any number it states must already exist in
the evidence, otherwise that statement is dropped.
"""

import json
import re

from pydantic import BaseModel, Field, ValidationError

from app.ai.llm_provider import LLMError, LLMProvider
from app.ai.prompts import INSIGHT_SYSTEM, INSIGHT_USER


class _Finding(BaseModel):
    text: str = Field(min_length=3, max_length=800)
    evidence: list[str] = Field(default_factory=list, max_length=10)


class InsightResponse(BaseModel):
    executive_summary: str = Field(min_length=10, max_length=1500)
    key_findings: list[_Finding] = Field(default_factory=list, max_length=10)
    positive_trends: list[_Finding] = Field(default_factory=list, max_length=6)
    negative_trends: list[_Finding] = Field(default_factory=list, max_length=6)
    anomaly_explanations: list[_Finding] = Field(default_factory=list, max_length=8)
    recommendations: list[_Finding] = Field(default_factory=list, max_length=8)
    caveats: list[str] = Field(default_factory=list, max_length=8)


def build_evidence(analytics: dict) -> dict:
    """Compact, aggregate-only evidence. No raw rows are included."""
    stats = analytics.get("statistics", {})
    return {
        "profile": analytics.get("dataset_overview", {}),
        "row_count": analytics.get("row_count"),
        "filters": analytics.get("filters", []),
        "kpis": [
            {k: kpi.get(k) for k in ("id", "name", "value", "format", "status", "formula", "assumptions", "comparison")}
            for kpi in analytics.get("kpis", [])[:16]
        ],
        "charts": [
            {"id": c["id"], "title": c["title"], "type": c["type"], "top_points": c["data"][:6]}
            for c in analytics.get("charts", [])[:6] if c["type"] != "scatter"
        ],
        "time_series": [
            {k: ts.get(k) for k in ("measure", "granularity", "periods", "trend", "best_period", "worst_period", "overall_change_pct")}
            for ts in stats.get("time_series", [])
        ],
        "group_aggregations": [
            {"group_column": g["group_column"], "measure": g["measure"], "aggregation": g["aggregation"],
             "top_groups": g["rows"][:5], "groups_total": g["groups_total"]}
            for g in stats.get("group_aggregations", [])
        ],
        "correlations": stats.get("correlation", {}).get("top_pairs", [])[:5],
        "anomalies": [
            {k: a.get(k) for k in ("id", "type", "column", "severity", "observed_value", "expected_range", "method", "change_pct")}
            for a in analytics.get("anomalies", {}).get("items", [])[:8]
        ],
    }


_NUM_RE = re.compile(r"(?<![\w.])[-+]?\$?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*([kKmMbB](?![a-zA-Z]))?\s*(%)?")


def _numbers_in(text: str) -> list[float]:
    out = []
    for m in _NUM_RE.finditer(text):
        whole, frac, suffix, _pct = m.groups()
        try:
            v = float(whole.replace(",", "") + (frac or ""))
        except ValueError:
            continue
        if suffix:
            v *= {"k": 1e3, "m": 1e6, "b": 1e9}[suffix.lower()]
        out.append(v)
    return out


def _evidence_numbers(evidence: dict) -> list[float]:
    nums: list[float] = []

    def walk(o):
        if isinstance(o, bool):
            return
        if isinstance(o, (int, float)):
            nums.append(float(o))
        elif isinstance(o, str):
            nums.extend(_numbers_in(o))
        elif isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(evidence)
    extra = []
    for v in nums:
        extra.extend([v * 100, v / 100, abs(v)])  # ratio <-> percent and sign-less mentions
    return nums + extra


def _grounded(value: float, pool: list[float]) -> bool:
    if abs(value) <= 10 and float(value).is_integer():
        return True  # small counts ("top 3", "2 regions") and ordinals
    for e in pool:
        tol = max(abs(e) * 0.015, 0.051)  # ~1.5% relative (rounding/K-M suffixes) or 0.05 absolute
        if abs(value - e) <= tol:
            return True
    return False


def check_grounding(text: str, pool: list[float]) -> list[float]:
    """Return the numbers in `text` that do not appear in the evidence."""
    return [v for v in _numbers_in(text) if not _grounded(v, pool)]


def generate(provider: LLMProvider, dataset_name: str, analytics: dict) -> tuple[list[dict], dict]:
    evidence = build_evidence(analytics)
    user = INSIGHT_USER.format(dataset_name=dataset_name, evidence=json.dumps(evidence, default=str)[:24000])
    raw = provider.complete_json(INSIGHT_SYSTEM, user)
    try:
        parsed = InsightResponse.model_validate(raw)
    except ValidationError as exc:
        raise LLMError(f"LLM response failed schema validation ({exc.error_count()} errors).") from None

    pool = _evidence_numbers(evidence)
    valid_ids = {"profile", "correlation", "time_series"} | {k["id"] for k in evidence["kpis"]} \
        | {c["id"] for c in evidence["charts"]} | {a["id"] for a in evidence["anomalies"]} \
        | {f"group:{g['group_column']}" for g in evidence["group_aggregations"]}
    rejected: list[dict] = []
    items: list[dict] = []

    unsupported = check_grounding(parsed.executive_summary, pool)
    if unsupported:
        raise LLMError(f"Executive summary contains numbers not present in the evidence: {unsupported[:3]}")
    items.append({"type": "executive_summary", "text": parsed.executive_summary, "evidence": ["profile"], "values": {}})

    for field, kind in (("key_findings", "key_finding"), ("positive_trends", "positive_trend"),
                        ("negative_trends", "negative_trend"), ("anomaly_explanations", "anomaly"),
                        ("recommendations", "recommendation")):
        for f in getattr(parsed, field):
            bad = check_grounding(f.text, pool)
            if bad:
                rejected.append({"type": kind, "text": f.text, "reason": f"unsupported numbers {bad[:3]}"})
                continue
            items.append({"type": kind, "text": f.text, "evidence": [e for e in f.evidence if e in valid_ids], "values": {}})
    for c in parsed.caveats:
        if not check_grounding(c, pool):
            items.append({"type": "caveat", "text": c, "evidence": [], "values": {}})
    items.append({"type": "caveat", "text": "AI-generated interpretation of computed metrics; numbers were verified against the analytics evidence.",
                  "evidence": [], "values": {}})
    validation = {"schema_valid": True, "statements_rejected": len(rejected), "rejected": rejected[:10]}
    return items, validation
