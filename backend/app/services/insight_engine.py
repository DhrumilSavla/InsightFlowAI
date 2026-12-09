"""Insight generation.

1. Rule-based insights are always produced from computed analytics (works without an LLM).
2. If an LLM is configured AND the user consented, the LLM rewrites/interprets the same evidence;
   its output is schema-validated and every number it states is checked against the evidence.
   Any failure falls back to the rule-based insights.
"""

import logging
import uuid

from app.ai import insight_agent
from app.ai.llm_provider import LLMError, get_provider
from app.utils.formatting import fmt_number

logger = logging.getLogger("insightflow.insights")

INSIGHT_TYPES = ("executive_summary", "key_finding", "positive_trend", "negative_trend", "anomaly",
                 "recommendation", "caveat")


def _item(kind: str, text: str, evidence: list[str] | None = None, **values) -> dict:
    return {"type": kind, "text": text, "evidence": evidence or [], "values": values}


def rule_based_insights(dataset_name: str, analytics: dict) -> list[dict]:
    items: list[dict] = []
    if analytics.get("empty"):
        return [_item("executive_summary", "There is no data to analyse for the current selection."),
                _item("caveat", "Insufficient evidence: no rows matched.")]
    ov = analytics.get("dataset_overview", {})
    kpis = [k for k in analytics.get("kpis", []) if k["status"] == "calculated" and k["value"] is not None]
    stats = analytics.get("statistics", {})
    anomalies = analytics.get("anomalies", {}).get("items", [])
    charts = analytics.get("charts", [])

    # --- key findings -----------------------------------------------------------------------
    headline = [k for k in kpis if k["id"] != "total_records"][:4]
    for k in headline:
        items.append(_item("key_finding", f"{k['name']}: {fmt_number(k['value'], k['format'])} ({k['description']})",
                           [k["id"]], value=k["value"]))

    for g in stats.get("group_aggregations", [])[:2]:
        rows = g.get("rows") or []
        if len(rows) >= 2 and rows[0].get("share_pct") is not None:
            top = rows[0]
            what = f"total {g['measure']}" if g.get("measure") else "records"
            items.append(_item(
                "key_finding",
                f"{top['group']} is the largest {g['group_column']} group, with {fmt_number(top['share_pct'], 'percent')} "
                f"of {what} ({fmt_number(top['value'])}), out of {g['groups_total']} groups.",
                [f"group:{g['group_column']}"], share_pct=top["share_pct"], value=top["value"]))
            if top["share_pct"] >= 50:
                items.append(_item(
                    "recommendation",
                    f"{fmt_number(top['share_pct'], 'percent')} of {what} is concentrated in {top['group']}. "
                    "Review dependency on this single group and whether diversification is a goal.",
                    [f"group:{g['group_column']}"], share_pct=top["share_pct"]))

    corr = stats.get("correlation", {}).get("top_pairs", [])
    strong = [p for p in corr if abs(p["r"]) >= 0.6]
    if strong:
        p = strong[0]
        items.append(_item(
            "key_finding",
            f"{p['column_a']} and {p['column_b']} have a {p['strength']} {p['direction']} correlation "
            f"(r = {p['r']:.2f}, n = {p['n']}). This shows association, not causation.",
            ["correlation"], r=p["r"]))

    # --- trends ---------------------------------------------------------------------------------
    for ts in stats.get("time_series", [])[:1]:
        trend = ts.get("trend", {})
        change = ts.get("overall_change_pct")
        label = ts.get("measure") or "Record count"
        if trend.get("direction") in ("increasing", "decreasing") and change is not None:
            kind = "positive_trend" if trend["direction"] == "increasing" else "negative_trend"
            items.append(_item(
                kind,
                f"{label} shows a {trend['direction']} trend across {ts['periods']} {ts['granularity']}s "
                f"(R² = {trend['r_squared']:.2f}); the last period is {fmt_number(change, 'percent')} versus the first.",
                ["time_series"], change_pct=change))
            if kind == "negative_trend":
                items.append(_item("recommendation",
                                   f"Investigate the drivers behind the declining {label} trend, starting with the "
                                   f"weakest period ({(ts.get('worst_period') or {}).get('period', 'n/a')}).",
                                   ["time_series"]))
        elif ts.get("periods", 0) >= 3:
            items.append(_item("key_finding", f"{label} has no clear linear trend over {ts['periods']} {ts['granularity']}s.",
                               ["time_series"]))
        if ts.get("best_period") and ts.get("periods", 0) >= 3:
            items.append(_item("key_finding",
                               f"The highest {ts['granularity']} for {label} was {ts['best_period']['period']} "
                               f"({fmt_number(ts['best_period']['value'])}); the lowest was "
                               f"{ts['worst_period']['period']} ({fmt_number(ts['worst_period']['value'])}).",
                               ["time_series"]))

    for k in kpis:
        comp = k.get("comparison")
        if comp and comp.get("change_pct") is not None and abs(comp["change_pct"]) >= 1:
            kind = "positive_trend" if comp["change_pct"] > 0 else "negative_trend"
            items.append(_item(
                kind,
                f"{k['name'].split(' — ')[0]} moved {fmt_number(comp['change_pct'], 'percent')} from "
                f"{comp['previous_period']} ({fmt_number(comp['previous_value'], k['format'])}) to "
                f"{comp['current_period']} ({fmt_number(comp['current_value'], k['format'])})."
                + (" The latest period may be incomplete." if comp.get("partial_latest_period") else ""),
                [k["id"]], change_pct=comp["change_pct"]))

    # --- anomalies ------------------------------------------------------------------------------
    for a in anomalies[:4]:
        if a["severity"] in ("high", "medium"):
            items.append(_item("anomaly", f"Potential anomaly ({a['severity']}): {a['explanation']}", [a["id"]]))
    if any(a["severity"] == "high" and a["type"] == "outlier" for a in anomalies):
        items.append(_item("recommendation",
                           "Verify the high-severity outlier records against source systems before using totals "
                           "and averages for decisions; they may be valid extremes or data-entry errors.",
                           [a["id"] for a in anomalies if a["severity"] == "high"][:5]))

    # --- data quality -----------------------------------------------------------------------------
    if ov.get("duplicate_rows"):
        items.append(_item("recommendation",
                           f"Remove or review the {ov['duplicate_rows']} duplicate rows; they inflate counts and totals.",
                           ["profile"], duplicate_rows=ov["duplicate_rows"]))
    if (ov.get("missing_pct") or 0) >= 5:
        items.append(_item("recommendation",
                           f"{fmt_number(ov['missing_pct'], 'percent')} of cells are missing; consider the suggested "
                           "cleaning operations before relying on affected metrics.", ["profile"]))
    suggested = [k for k in analytics.get("kpis", []) if k["status"] == "suggested"]
    if suggested:
        items.append(_item("recommendation",
                           "Confirm the assumptions behind suggested metrics (" + ", ".join(k["name"] for k in suggested[:3])
                           + ") before reporting them.", [k["id"] for k in suggested[:3]]))

    # --- caveats --------------------------------------------------------------------------------
    if analytics.get("row_count", 0) < 30:
        items.append(_item("caveat", "The dataset is small (<30 rows), so statistical findings are uncertain."))
    if analytics.get("filters"):
        items.append(_item("caveat", "Insights reflect the active filters, not the full dataset."))
    items.append(_item("caveat", "Anomalies are potential statistical anomalies, not confirmed business problems."))

    # --- executive summary ----------------------------------------------------------------------
    parts = [f"{dataset_name} contains {fmt_number(analytics.get('row_count'), 'integer')} records across "
             f"{ov.get('column_count', 'n/a')} columns with a data-quality score of {ov.get('quality_score', 'n/a')}/100."]
    if headline:
        parts.append(f"{headline[0]['name']} is {fmt_number(headline[0]['value'], headline[0]['format'])}.")
    trend_items = [i for i in items if i["type"] in ("positive_trend", "negative_trend")]
    if trend_items:
        parts.append(trend_items[0]["text"])
    n_anom = analytics.get("anomalies", {}).get("total_detected", 0)
    if n_anom:
        parts.append(f"{n_anom} potential statistical anomalies were flagged for review.")
    items.insert(0, _item("executive_summary", " ".join(parts), ["profile"] + [k["id"] for k in headline[:1]]))
    return items


def generate_insights(dataset_name: str, analytics: dict, *, allow_llm: bool) -> dict:
    """Returns {generation_id, source, items, validation, fallback_reason}."""
    generation_id = str(uuid.uuid4())
    rules = rule_based_insights(dataset_name, analytics)
    result = {"generation_id": generation_id, "source": "rules", "items": rules, "validation": None,
              "fallback_reason": None}
    if not allow_llm:
        result["fallback_reason"] = "LLM not configured or not consented; rule-based insights used."
        return result
    provider = get_provider()
    if provider is None:
        result["fallback_reason"] = "No LLM provider configured."
        return result
    try:
        items, validation = insight_agent.generate(provider, dataset_name, analytics)
    except (LLMError, ValueError) as exc:
        logger.warning("LLM insight generation failed, using rules: %s", exc)
        result["fallback_reason"] = f"LLM output rejected: {str(exc)[:200]}"
        return result
    result.update(source=f"llm:{provider.name}", items=items, validation=validation)
    return result
