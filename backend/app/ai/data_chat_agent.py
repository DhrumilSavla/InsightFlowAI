"""Chat With Your Data: question -> validated plan (allowlisted operation) -> execution -> answer.

Planning uses an LLM when configured and consented (it only returns a JSON plan, never code/SQL),
otherwise a deterministic rule-based parser. Either way the plan is validated against the dataset
schema before execution, and the natural-language answer is produced from the computed result.
"""

import difflib
import json
import logging
import re

from app.ai.llm_provider import LLMError, get_provider
from app.ai.prompts import CHAT_PLANNER_SYSTEM, CHAT_PLANNER_USER
from app.core.exceptions import ValidationFailed
from app.services import data_profiler as P
from app.services import query_engine as Q
from app.utils.formatting import fmt_number
from app.utils.semantics import HINT_KEYWORDS, tokens

logger = logging.getLogger("insightflow.chat")

HIGH_WORDS = {"top", "highest", "most", "best", "largest", "biggest", "max", "maximum", "greatest", "leading"}
LOW_WORDS = {"lowest", "least", "worst", "smallest", "bottom", "min", "minimum", "fewest", "weakest"}
TREND_WORDS = {"trend", "trends", "over", "monthly", "weekly", "daily", "yearly", "quarterly", "annually",
               "timeline", "growth", "evolution", "history"}
GRAN_WORDS = {"daily": "day", "day": "day", "days": "day", "weekly": "week", "week": "week", "weeks": "week",
              "monthly": "month", "month": "month", "months": "month", "quarterly": "quarter", "quarter": "quarter",
              "quarters": "quarter", "yearly": "year", "annually": "year", "annual": "year", "year": "year", "years": "year"}
AGG_WORDS = {"average": "mean", "avg": "mean", "mean": "mean", "total": "sum", "sum": "sum", "median": "median",
             "minimum": "min", "maximum": "max"}
CHAT_LLM_TIMEOUT = 15  # seconds; a slow model must not stall the chat, the rule planner answers instead
MONEY_WORDS = ("how much", "spend", "spent", "spending", "money", "earn", "earned", "paid", "pay ", "worth")
STOP_VALUE_WORDS = {"what", "which", "show", "give", "total", "average", "revenue", "sales", "much", "many", "with",
                    "from", "that", "this", "have", "were", "there", "their", "about", "based", "different", "each"}
FOLLOW_UP_PREFIXES = ("what about", "how about", "and ", "same for", "now ", "also ", "what if", "instead")


def _stem(t: str) -> str:
    for suffix in ("ability", "able"):  # profitable / profitability -> profit
        if t.endswith(suffix) and len(t) - len(suffix) >= 4:
            return t[: -len(suffix)]
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"  # categories -> category
    return t[:-1] if len(t) > 3 and t.endswith("s") and not t.endswith("ss") else t


# Tokens that only carry a unit or an id marker; a question naming "discount" means Discount_Percent.
GENERIC_COL_TOKENS = {"id", "no", "number", "name", "code", "date", "total", "of"}
UNIT_COL_TOKENS = {"inr", "usd", "eur", "gbp", "rs", "rupee", "pct", "percent", "percentage", "perc"}


class _Matcher:
    def __init__(self, profile: dict) -> None:
        self.profile = profile
        self.cols = profile["columns"]
        self.types = {c["name"]: c["detected_type"] for c in self.cols}

    def columns_in(self, question: str) -> list[str]:
        """Columns mentioned in the question, ordered by position of first mention."""
        q_toks = [_stem(t) for t in tokens(question)]
        q_text = " " + " ".join(q_toks) + " "
        found: dict[str, int] = {}
        spans: dict[str, tuple[int, int]] = {}  # character span of the matched text in q_text
        for c in self.cols:
            c_toks = [_stem(t) for t in tokens(c["name"])]
            if not c_toks:
                continue
            phrase = " " + " ".join(c_toks) + " "
            if phrase in q_text:
                found[c["name"]] = q_text.index(phrase)
                spans[c["name"]] = (found[c["name"]], found[c["name"]] + len(phrase))
                continue
            # Partial match: the distinctive (non-generic) tokens of the column all appear in the question.
            distinctive = ([t for t in c_toks if t not in GENERIC_COL_TOKENS | UNIT_COL_TOKENS]
                           or [t for t in c_toks if t not in GENERIC_COL_TOKENS])
            if distinctive and all(t in q_toks for t in distinctive):
                found[c["name"]] = q_text.index(" " + distinctive[0] + " ")
                last = distinctive[-1]
                spans[c["name"]] = (found[c["name"]], q_text.index(" " + last + " ", found[c["name"]]) + len(last) + 2)
                continue
            # Head noun: "segment" names Customer_Segment, "status" names Order_Status, when no other
            # column ends in or contains that word.
            head = distinctive[-1] if distinctive else None
            if head and len(head) >= 4 and head in q_toks and sum(
                    head in [_stem(t) for t in tokens(o["name"])] for o in self.cols) == 1:
                found[c["name"]] = q_text.index(" " + head + " ")
                spans[c["name"]] = (found[c["name"]], found[c["name"]] + len(head) + 2)
                continue
            # Fuzzy single-token match for typos (e.g. "revnue").
            if len(c_toks) == 1 and len(c_toks[0]) >= 5:
                close = difflib.get_close_matches(c_toks[0], q_toks, n=1, cutoff=0.84)
                if close:
                    found[c["name"]] = q_text.index(" " + close[0] + " ")
        # A match inside a longer match is not a separate mention: "customer segment" names Customer_Segment,
        # not also Customer_ID.
        dropped: set[str] = set()
        for name, (a, b) in list(spans.items()):
            if any(o != name and oa <= a and b <= ob and (ob - oa) > (b - a) for o, (oa, ob) in spans.items()):
                # Named again on its own later ("best sub-category in every category")? Keep that mention.
                text = q_text[a:b]
                again = next((i for i in range(len(q_text)) if q_text.startswith(text, i) and not any(
                    o != name and oa <= i and i + len(text) <= ob for o, (oa, ob) in spans.items())), None)
                if again is not None:
                    found[name], spans[name] = again, (again, again + len(text))
                    continue
                found.pop(name, None)
                dropped.add(name)
        # Adjacent dimension mentions modify each other: in "product category" the head noun (category) is
        # the column. Only between dimensions: in "segment revenue" both columns are meant.
        dims = {n for n in spans if self.types.get(n) != "numeric"}
        for name, (a, b) in list(spans.items()):
            if name in dims and name in found and any(
                    o != name and o in found and o in dims and oa == b - 1 for o, (oa, ob) in spans.items()):
                found.pop(name, None)
                dropped.add(name)
        # Semantic synonyms (e.g. "sales" -> a revenue column) when nothing matched directly.
        for hint in ("revenue", "cost", "profit", "salary", "conversions", "clicks", "impressions", "stock",
                     "customer", "product", "region", "department", "employee", "campaign"):
            words = {_stem(w) for w in HINT_KEYWORDS[hint]}
            hit = next((t for t in q_toks if t in words), None)
            if hit is None:
                continue
            if any(hint in P.column_map(self.profile)[f].get("semantic_hints", []) for f in found):
                continue
            pos = q_text.index(" " + hit + " ")
            if any(a <= pos < b - 1 for a, b in spans.values()):
                continue  # the word is already part of a column mention ("product" in "product category")
            cand = next((c for c in self.cols if hint in c.get("semantic_hints", []) and c["name"] not in found
                         and c["name"] not in dropped
                         and c["detected_type"] in ("numeric", "categorical", "identifier", "boolean")), None)
            if cand:
                found[cand["name"]] = q_text.index(" " + hit + " ")
        return [k for k, _ in sorted(found.items(), key=lambda kv: kv[1])]

    def values_in(self, question: str, exclude_cols: set[str] = frozenset()) -> list[tuple[str, str]]:
        """(column, value) pairs for category values mentioned in the question."""
        ql = " " + re.sub(r"\s+", " ", question.lower()) + " "
        out = []
        for c in self.cols:
            if c["detected_type"] not in ("categorical", "boolean") or c["name"] in exclude_cols:
                continue
            for tv in (c.get("categorical") or {}).get("top_values", []) + [{"value": v} for v in c.get("_all_values", [])]:
                v = str(tv["value"])
                if len(v) < 2:
                    continue
                if re.search(r"(?<![\w])" + re.escape(v.lower()) + r"(?![\w])", ql):
                    if not any(oc == c["name"] and ov.lower() == v.lower() for oc, ov in out):
                        out.append((c["name"], v))
        # Loose match: "laptops" -> "Laptop Pro 14" when exactly one value of a column starts with that word.
        col_words = {_stem(t) for c in self.cols for t in tokens(c["name"])}
        col_words |= {_stem(t) for _, v in out for t in tokens(v)}
        q_toks = [_stem(t) for t in tokens(question)]
        for c in self.cols:
            if c["detected_type"] != "categorical" or c["name"] in exclude_cols or any(oc == c["name"] for oc, _ in out):
                continue
            values = {str(v) for v in c.get("_all_values", [])} | {str(t["value"]) for t in (c.get("categorical") or {}).get("top_values", [])}
            for t in q_toks:
                if len(t) < 4 or t in col_words or t in STOP_VALUE_WORDS:
                    continue
                hits = {v for v in values if (tokens(v) or [""])[0].lower() in (t, t + "s")}
                if len({h.lower() for h in hits}) == 1:
                    out.append((c["name"], sorted(hits)[0]))
                    break
        return out


def _with_all_values(profile: dict, df) -> dict:
    """Attach full category lists (≤200) so value matching is not limited to the top 10."""
    prof = json.loads(json.dumps(profile))
    for c in prof["columns"]:
        if c["detected_type"] in ("categorical", "boolean") and c["unique_count"] <= 200 and c["name"] in df.columns:
            c["_all_values"] = [str(v) for v in df[c["name"]].dropna().astype(str).unique()[:200]]
    return prof



GROUP_PATTERN = (r"\b(?:by|per|each|for every|for each|for all|for different|across|based on|grouped by|split by|"
                 r"broken down by|breakdown of|breakdown by|break down by|among|of different|of each|of all|in each)"
                 r"\s+([a-z0-9 _-]+)")
EVERY_GROUP = re.compile(r"\b(?:each|every|per|all)\b")
SUBGROUP_LINK = re.compile(r"\b(?:and|both|within|inside|each|every|per|with|under|wise)\b")
COUNT_PHRASES = ("count", "number of", "how many", "records", "most common", "frequent", "often", "popular",
                 "most used", "least used", "used the most", "used most", "times")
PERCENT_WORDS = ("percent", "percentage", "%", "share of", "proportion", "fraction", "ratio of", "rate of")
MONTHS = {m: i for i, names in enumerate([("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
                                          ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
                                          ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
                                          ("dec", "december")], start=1) for m in names}


def _is_id_like(col: str) -> bool:
    return any(t in {"id", "code", "no", "number"} for t in tokens(col.lower()))


def _date_filters(ql: str, profile: dict, df) -> list[dict]:
    """Date ranges named in the question: "in March 2025", "during 2024", "in Q3 2025", "in march"."""
    import pandas as pd

    dcols = P.date_columns(profile)
    if not dcols or dcols[0]["name"] not in df.columns:
        return []
    dcol = dcols[0]["name"]
    dates = pd.to_datetime(df[dcol], errors="coerce").dropna()
    if dates.empty:
        return []
    latest = dates.max()
    month_re = "|".join(sorted(MONTHS, key=len, reverse=True))
    mm = (re.search(rf"\b(?:in|during|for|of|on)\s+({month_re})\b(?:\s*,?\s*(\d{{4}}))?", ql)
          or re.search(rf"\b({month_re})\s+(\d{{4}})\b", ql))
    qq = re.search(r"\bq([1-4])\s*(\d{4})?\b", ql)
    hh = re.search(r"\b(first|second|1st|2nd)\s+half(?:\s+of)?(?:\s+(?:the\s+)?(?:year|(\d{4})))?|\bh([12])\s*(\d{4})?\b", ql)
    yy = re.search(r"\b(?:in|during|for|of|year)\s+(\d{4})\b", ql)
    if mm:
        month = MONTHS[mm.group(1)]
        year = int(mm.group(2)) if mm.group(2) else (latest.year if month <= latest.month else latest.year - 1)
        start = pd.Timestamp(year=year, month=month, day=1)
        end = start + pd.offsets.MonthEnd(0)
    elif qq:
        qn = int(qq.group(1))
        year = int(qq.group(2)) if qq.group(2) else latest.year
        start = pd.Timestamp(year=year, month=3 * qn - 2, day=1)
        end = start + pd.offsets.QuarterEnd(0)
    elif hh:
        first = hh.group(1) in ("first", "1st") if hh.group(1) else hh.group(3) == "1"
        year = int(hh.group(2) or hh.group(4) or 0) or latest.year
        start = pd.Timestamp(year=year, month=1 if first else 7, day=1)
        end = pd.Timestamp(year=year, month=6 if first else 12, day=30 if first else 31)
    elif yy:
        year = int(yy.group(1))
        start, end = pd.Timestamp(year=year, month=1, day=1), pd.Timestamp(year=year, month=12, day=31)
    else:
        return []
    return [{"column": dcol, "op": "between",
             "value": [start.strftime("%Y-%m-%d 00:00:00"), end.strftime("%Y-%m-%d 23:59:59")]}]


def rule_plan(question: str, profile: dict, df, context: dict | None) -> dict:
    """Fresh plan for the question; falls back to merging with the previous plan for follow-ups
    ("what about by quarter?", "and for West?") or when the question alone is not answerable."""
    ql = question.lower().strip()
    explicit_follow = ql.startswith(FOLLOW_UP_PREFIXES)
    if context and context.get("plan") and explicit_follow:
        merged = _plan(question, profile, df, context)
        if merged is not None:
            return merged
    fresh = _plan(question, profile, df, None)
    if fresh["operation"] == "unsupported" and context and context.get("plan"):
        merged = _plan(question, profile, df, context)
        if merged is not None:
            return merged
    return fresh


def _plan(question: str, profile: dict, df, context: dict | None) -> dict | None:
    prof = _with_all_values(profile, df)
    m = _Matcher(prof)
    ql = question.lower().strip()
    # "segment-wise revenue" / "region wise sales" -> "by segment" / "by region"
    ql = re.sub(r"\b([a-z0-9_]+)[\s-]?wise\b", r"by \1", ql)
    question = ql
    toks = set(tokens(ql))
    mentioned = m.columns_in(question)
    numeric = [c for c in mentioned if m.types[c] == "numeric"]
    cats = [c for c in mentioned if m.types[c] in ("categorical", "boolean", "identifier")]
    bools = [c for c in mentioned if m.types[c] == "boolean"]
    dates = [c for c in mentioned if m.types[c] == "datetime"]
    primary = (P.measures(profile) or [None])[0]
    primary_name = primary["name"] if primary else None
    if not numeric and primary_name and any(w in f"{ql} " for w in MONEY_WORDS):
        numeric = [primary_name]  # "how much did enterprise customers spend" -> the revenue-like measure

    def default_agg(col):
        if col is None:
            return "count"
        c = P.column_map(profile)[col]
        return "sum" if P.is_additive(c) else "mean"

    explicit_agg = next((AGG_WORDS[t] for t in tokens(ql) if t in AGG_WORDS), None)
    group_match = re.search(GROUP_PATTERN, ql)
    group_col = None
    if group_match:
        gcols = m.columns_in(group_match.group(1))
        group_col = next((c for c in gcols if m.types[c] in ("categorical", "boolean", "identifier")), None)

    # Follow-up: reuse the previous plan, overriding what the new message specifies.
    is_follow = context is not None
    value_pairs = m.values_in(question)

    date_filters = _date_filters(ql, profile, df)

    def filters_from_values(skip_col=None):
        return [{"column": c, "op": "eq", "value": v} for c, v in value_pairs if c != skip_col] + date_filters

    def second_dim(gb):
        """A second dimension named alongside the first ("region and city", "city in each region")."""
        if not gb or not SUBGROUP_LINK.search(ql):
            return None
        value_cols = {c for c, _ in value_pairs}
        return next((c for c in cats if c != gb and c not in value_cols and m.types[c] == "categorical"
                     and not _is_id_like(c)), None)

    if is_follow and context.get("plan"):
        prev = json.loads(json.dumps(context["plan"]))
        pp = prev.get("params", {})
        if group_col or (cats and prev["operation"] in ("aggregate", "top_n")):
            pp["group_by"] = group_col or cats[0]
        if numeric:
            for key in ("measure", "column_a"):
                if key in pp:
                    pp[key] = numeric[0]
                    break
            if pp.get("measure") and "agg" in pp and pp["agg"] == "count":
                pp["agg"] = default_agg(numeric[0])
        if explicit_agg and "agg" in pp:
            pp["agg"] = explicit_agg
        g = next((GRAN_WORDS[t] for t in tokens(ql) if t in GRAN_WORDS), None)
        if g and prev["operation"] == "time_series":
            pp["granularity"] = g
        new_filters = filters_from_values(pp.get("group_by"))
        if new_filters:
            prev["filters"] = new_filters
        if numeric or cats or group_col or new_filters or explicit_agg or g:
            prev["params"] = pp
            return prev
        return None

    if "correlat" in ql or "relationship between" in ql or "related to" in ql:
        if len(numeric) >= 2:
            return {"operation": "correlation", "params": {"column_a": numeric[0], "column_b": numeric[1]}}
    if any(w in ql for w in ("missing", "null value", "empty value", "blank")):
        return {"operation": "missing_values", "params": {}}
    if any(w in ql for w in ("anomal", "outlier", "unusual", "strange", "suspicious")):
        return {"operation": "anomalies", "params": {}}
    if any(w in ql for w in ("distribution", "histogram", "spread of")) and mentioned and not group_col:
        return {"operation": "distribution", "params": {"column": mentioned[0]}, "filters": filters_from_values()}

    if "compare" in ql or " vs " in f" {ql} " or "versus" in ql or "difference between" in ql:
        by_col: dict[str, list[str]] = {}
        for c, v in value_pairs:
            by_col.setdefault(c, []).append(v)
        multi = next(((c, vs) for c, vs in by_col.items() if len(vs) >= 2), None)
        if multi:
            measure = numeric[0] if numeric else primary_name
            return {"operation": "compare_groups",
                    "params": {"group_by": multi[0], "values": multi[1], "measure": measure,
                               "agg": explicit_agg or default_agg(measure)},
                    "filters": [f for f in filters_from_values() if f["column"] != multi[0]]}
        if len(numeric) >= 2:
            return {"operation": "correlation", "params": {"column_a": numeric[0], "column_b": numeric[1]}}

    if toks & TREND_WORDS or "over time" in ql or (group_match and any(t in GRAN_WORDS for t in tokens(group_match.group(1)))):
        date_cols = dates or [c["name"] for c in P.date_columns(profile)]
        if date_cols:
            measure = numeric[0] if numeric else primary_name
            dcol = P.column_map(profile)[date_cols[0]]
            mcol = P.column_map(profile).get(measure) if measure else None
            _m, agg = P.time_measure(mcol, dcol)
            gran = next((GRAN_WORDS[t] for t in tokens(ql) if t in GRAN_WORDS), None) \
                or (dcol.get("datetime") or {}).get("recommended_granularity", "month")
            if gran == "hour":
                gran = "day"
            return {"operation": "time_series",
                    "params": {"date_column": date_cols[0], "measure": _m["name"] if _m else None,
                               "agg": explicit_agg or agg, "granularity": gran},
                    "filters": filters_from_values()}

    limit_match = re.search(r"\b(?:top|bottom|first|last)\s+(\d{1,2})\b", ql)
    if toks & (HIGH_WORDS | LOW_WORDS) or ql.startswith("which") or ql.startswith("who"):
        gb = group_col or next((c for c in cats if c not in {cv[0] for cv in value_pairs}), None) or (cats[0] if cats else None)
        if gb is None:
            dims = P.dimensions(profile)
            gb = dims[0]["name"] if dims else None
        if gb is not None:
            measure = next((c for c in numeric if c != gb), None)
            if measure is None and not (any(w in ql for w in COUNT_PHRASES)
                                        or any(m.types[c] == "identifier" or _is_id_like(c) for c in cats if c != gb)):
                measure = primary_name
            agg = explicit_agg or default_agg(measure)
            sub = second_dim(gb)
            n = int(limit_match.group(1)) if limit_match else None
            params = {"group_by": gb, "subgroup_by": sub, "measure": measure, "agg": agg,
                      "order": "asc" if toks & LOW_WORDS else "desc", "limit": n or (1 if sub else 5)}
            if sub and EVERY_GROUP.search(ql):
                # "top city in each region": every parent, with its leading child(ren).
                params.update(limit=50, sub_limit=n or 1)
            return {"operation": "top_n", "params": params, "filters": filters_from_values(gb)}

    if value_pairs and not group_col and not numeric and any(w in ql for w in PERCENT_WORDS):
        # "what percentage of orders were cancelled" -> matching rows and their share of all rows.
        return {"operation": "count_rows", "params": {}, "filters": filters_from_values()}

    if "how many" in ql or "count" in toks or "number of" in ql:
        target = next((c for c in cats if c not in {cv[0] for cv in value_pairs}), None)
        if group_col:
            return {"operation": "aggregate", "params": {"group_by": group_col, "subgroup_by": second_dim(group_col),
                                                         "measure": None, "agg": "count"},
                    "filters": filters_from_values(group_col)}
        if target and (any(w in ql for w in ("unique", "distinct", "different"))
                       or m.types.get(target) == "identifier" or _is_id_like(target)):
            return {"operation": "aggregate", "params": {"measure": target, "agg": "distinct_count"},
                    "filters": filters_from_values()}
        return {"operation": "count_rows", "params": {}, "filters": filters_from_values()}

    if bools and (group_col or len(cats) > 1):
        # Boolean flag by a dimension -> rate of true values per group (e.g. attrition by department).
        gb = group_col or next(c for c in cats if c != bools[0])
        return {"operation": "aggregate",
                "params": {"measure": bools[0], "agg": "mean", "group_by": gb, "order": "desc", "limit": 15},
                "filters": filters_from_values(gb)}

    if explicit_agg or numeric:
        measure = numeric[0] if numeric else primary_name
        if measure:
            return {"operation": "aggregate",
                    "params": {"measure": measure, "agg": explicit_agg or default_agg(measure),
                               "group_by": group_col, "subgroup_by": second_dim(group_col),
                               "order": "desc", "limit": 15},
                    "filters": filters_from_values(group_col)}

    if any(w in ql for w in ("describe", "summary", "summarize", "overview", "tell me about", "what is in")):
        return {"operation": "describe", "params": {"column": mentioned[0] if mentioned else None}}
    if mentioned:
        return {"operation": "describe", "params": {"column": mentioned[0]}, "filters": filters_from_values()}
    return {"operation": "unsupported", "params": {"reason": "I could not map the question to a column or analysis."}}


def _schema_text(profile: dict, df) -> str:
    """Column list for the planner: types, all category values (up to 25), numeric ranges, date ranges."""
    lines = []
    for c in profile["columns"]:
        name, typ = c["name"], c["detected_type"]
        detail = ""
        if typ in ("categorical", "boolean"):
            vals = [str(v) for v in df[name].dropna().astype(str).unique()[:25]] if name in df.columns else                 [str(t["value"]) for t in (c.get("categorical") or {}).get("top_values", [])]
            detail = "values: " + ", ".join(vals) + (" ..." if c.get("unique_count", 0) > 25 else "")
        elif typ == "numeric" and c.get("numeric"):
            n = c["numeric"]
            detail = f"range {n.get('min')} to {n.get('max')}"
        elif typ == "datetime" and c.get("datetime"):
            d = c["datetime"]
            detail = f"DATE RANGE {str(d.get('min'))[:10]} to {str(d.get('max'))[:10]}"
        elif typ == "identifier":
            detail = f"{c.get('unique_count')} unique IDs"
        hints = c.get("semantic_hints") or []
        lines.append(f"- {name} ({typ}{', ' + '/'.join(hints) if hints else ''})" + (f": {detail}" if detail else ""))
    return "\n".join(lines)


def llm_plan(question: str, profile: dict, context: dict | None, df=None) -> dict:
    provider = get_provider()
    if provider is None:
        raise LLMError("No provider")
    schema = _schema_text(profile, df) if df is not None else _schema_text(profile, __import__("pandas").DataFrame())
    ctx = json.dumps({"question": context.get("question"), "plan": context.get("plan")}) if context else ""
    raw = provider.complete_json(CHAT_PLANNER_SYSTEM, CHAT_PLANNER_USER.format(schema=schema, context=ctx, question=question),
                                 max_tokens=1024, timeout=CHAT_LLM_TIMEOUT)
    return {"operation": raw.get("operation"), "params": raw.get("params") or {}, "filters": raw.get("filters") or []}


# ----------------------------------------------------------------------------- answers

def _label(name: str | None, profile: dict) -> str:
    if not name:
        return "records"
    return P.column_map(profile).get(name, {}).get("label", name)


def _fmt_for(measure: str | None, agg: str, profile: dict) -> str:
    if measure is None or agg in ("count", "distinct_count"):
        return "integer"
    col = P.column_map(profile).get(measure, {})
    if col.get("detected_type") == "boolean":
        return "ratio"
    h = set(col.get("semantic_hints", []))
    if "currency" in h:
        return "currency"
    if "percentage" in h:
        return "percent"
    return "number"


AGG_TEXT = {"sum": "total", "mean": "average", "median": "median", "min": "minimum", "max": "maximum",
            "count": "count of", "distinct_count": "number of distinct"}



def _filter_text(f, profile: dict) -> str:
    label = _label(f.column, profile)
    v = f.value
    if f.op == "between" and isinstance(v, list) and len(v) == 2:
        a, b = str(v[0])[:10], str(v[1])[:10]
        return f"{label} from {a} to {b}"
    if f.op in ("in", "not_in") and isinstance(v, list):
        return f"{label} {'in' if f.op == 'in' else 'not in'} {', '.join(map(str, v))}"
    sym = {"eq": "=", "neq": "≠", "gt": ">", "gte": "≥", "lt": "<", "lte": "≤", "contains": "contains"}.get(f.op, f.op)
    return f"{label} {sym} {v}"


def _fix_non_additive(raw_plan: dict, profile: dict) -> str | None:
    """Summing a percentage, price or score is meaningless: average it instead and say so."""
    params = raw_plan.get("params") or {}
    measure, agg = params.get("measure"), params.get("agg")
    col = P.column_map(profile).get(measure) if measure else None
    if agg == "sum" and col and col["detected_type"] == "numeric" and not P.is_additive(col):
        params["agg"] = "mean"
        return f"{_label(measure, profile)} cannot be meaningfully added up, so its average is shown instead."
    return None



METHOD_PHRASES = ("formula", "how is", "how are", "how do you calculate", "how to calculate", "how do i calculate",
                  "how was", "how were", "calculated", "computed", "what does", "meaning of", "define", "definition")
PERIOD_WORD = {"day": "day", "week": "week", "month": "month", "quarter": "quarter", "year": "year"}


def _asks_for_method(question: str) -> bool:
    ql = question.lower()
    return any(w in ql for w in METHOD_PHRASES)


def _change_summary(vals: list[dict], granularity: str) -> str:
    """Period-over-period % changes: latest, biggest rise, biggest fall."""
    ch = [r for r in vals if r.get("change_pct") is not None]
    if not ch:
        return ""
    unit = PERIOD_WORD.get(granularity, granularity)
    latest = ch[-1]
    up = max(ch, key=lambda r: r["change_pct"])
    down = min(ch, key=lambda r: r["change_pct"])
    txt = (f" {unit.capitalize()}-over-{unit} change: latest {latest['period']} {latest['change_pct']:+.1f}%"
           f"; biggest rise {up['period']} {up['change_pct']:+.1f}%")
    if down["change_pct"] < 0:
        txt += f"; biggest fall {down['period']} {down['change_pct']:+.1f}%"
    return txt + f". Every {unit}'s change is listed in the table below."


def method_text(plan, profile: dict) -> str | None:
    """Plain-language formula for what was computed. Deterministic: written from the plan, not by a model."""
    op, p = plan.operation, plan.params
    m = _label(p.get("measure"), profile) if p.get("measure") else None
    agg_formula = {
        "sum": f"add up {m} across the rows",
        "mean": f"sum of {m} ÷ number of rows with a value",
        "median": f"the middle value of {m} when sorted",
        "min": f"the smallest {m}", "max": f"the largest {m}",
        "count": "the number of rows", "distinct_count": f"the number of different {m} values",
    }
    filt = " Only rows matching the filters are included." if plan.filters else ""
    if op == "time_series":
        unit = PERIOD_WORD.get(p["granularity"], p["granularity"])
        what = agg_formula.get(p.get("agg"), "the value") if m else "the number of rows"
        return (f"each {unit}'s value = {what} for that {unit}. "
                f"Change % = ({unit} value − previous {unit} value) ÷ previous {unit} value × 100. "
                f"For example, a rise from 100 to 120 is (120 − 100) ÷ 100 × 100 = +20%.{filt}")
    if op in ("aggregate", "top_n"):
        what = agg_formula.get(p.get("agg"), "the value") if m else "the number of rows"
        if p.get("group_by") and p.get("subgroup_by"):
            pl, cl = _label(p["group_by"], profile), _label(p["subgroup_by"], profile)
            share = (f" % of {pl} = {cl} value ÷ its {pl} total × 100."
                     if p.get("agg") in ("sum", "count") else "")
            return (f"for each {pl}: {what}; then, inside each {pl}, the same for every {cl}, "
                    f"ranked within its {pl}.{share}{filt}")
        if p.get("group_by"):
            share = (" Share % = group value ÷ total of all groups × 100."
                     if p.get("agg") in ("sum", "count") else "")
            return f"for each {_label(p['group_by'], profile)}: {what}.{share}{filt}"
        return f"{what}.{filt}"
    if op == "count_rows":
        return "rows matching the filters ÷ all rows × 100." if plan.filters else "the number of rows."
    if op == "compare_groups":
        what = agg_formula.get(p.get("agg"), "the value") if m else "the number of rows"
        return f"for each compared group: {what}. Difference % = (first − second) ÷ second × 100.{filt}"
    if op == "correlation":
        return ("Pearson correlation r = covariance of the two columns ÷ (standard deviation of one × standard "
                "deviation of the other); it ranges from −1 to +1.")
    return None


def _in_pct(x) -> bool:
    """A part-of-whole share worth quoting in a sentence (negative values can push it outside 0-100)."""
    return x is not None and 0 <= x <= 100


def _explain_nested(op: str, p: dict, result: dict, profile: dict, what: str, fmt: str, ftxt: str) -> str:
    """Parent level first (Region), then the leading children inside each parent (City)."""
    rows, pn, cn = result["rows"], p["group_by"], p["subgroup_by"]
    pl, cl = _label(pn, profile), _label(cn, profile)
    ptotal, pshare = f"{pn} total", f"% of {pn}"
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(r[pn], []).append(r)
    direction = "lowest" if p.get("order") == "asc" else "highest"

    def child_list(items):
        return "; ".join(f"{r[cn]}: {fmt_number(r['value'], fmt)}"
                         + (f" ({r[pshare]:.1f}% of {r[pn]})" if _in_pct(r.get(pshare)) else "") for r in items)

    if op == "top_n" and len(groups) == 1:
        (parent, items), = groups.items()
        first = items[0]
        share = (f", {first['parent_share_pct']:.1f}% of the total"
                 if first.get("parent_share_pct") is not None else "")
        txt = (f"{parent} has the {direction} {what} by {pl}: {fmt_number(first[ptotal], fmt)}{share}{ftxt}. "
               f"Within {parent}, the {cl} with the {direction} {what} is {first[cn]}: {fmt_number(first['value'], fmt)}"
               + (f" ({first[pshare]:.1f}% of {parent})" if _in_pct(first.get(pshare)) else "") + ".")
        if len(items) > 1:
            txt += f" Next in {parent}: {child_list(items[1:])}."
    else:
        parts = []
        for parent, items in list(groups.items())[:8]:
            head = items[0]
            share = f" ({head['parent_share_pct']:.1f}%)" if head.get("parent_share_pct") is not None else ""
            parts.append(f"{parent}: {fmt_number(head[ptotal], fmt)}{share}, led by {child_list(items[:3])}")
        intro = (f"Top {len(groups)} {pl} values by {what}" if op == "top_n" else f"{what[0].upper() + what[1:]} by {pl}")
        txt = f"{intro} and the {direction} {cl} in each{ftxt}: " + " | ".join(parts) + "."
        if len(groups) > 8:
            txt += f" ({len(groups)} {pl} values shown in the table.)"
    tp = result.get("top_pair")
    if tp and rows and tp[cn] != rows[0][cn]:
        txt += (f" Across all {pl} values, the single {cl} with the {direction} {what} is "
                f"{tp[cn]} ({tp[pn]}): {fmt_number(tp['value'], fmt)}.")
    if result.get("subgroups_total", 0) > len(rows):
        txt += (f" (The data has {result['groups_total']} {pl} values and "
                f"{result['subgroups_total']} {pl}–{cl} combinations; the table shows the leading ones.)")
    return txt


def explain(plan: Q.Plan, result: dict, profile: dict) -> str:
    op, p, rows = plan.operation, plan.params, result.get("rows", [])
    ftxt = ""
    if plan.filters:
        ftxt = " for " + " and ".join(_filter_text(f, profile) for f in plan.filters)
    if op == "unsupported":
        return ("I can't answer that with the available analyses. "
                + (p.get("reason") or "") + " Try asking for totals, averages, top groups, trends over time, "
                "comparisons between categories, distributions, correlations, missing values or anomalies.")
    if not rows:
        return "No data matched this question" + ftxt + "."
    if op in ("aggregate", "top_n"):
        measure, agg = p.get("measure"), p.get("agg", "sum")
        fmt = _fmt_for(measure, agg, profile)
        what = f"{AGG_TEXT[agg]} {_label(measure, profile)}" if measure else "record count"
        if result.get("nested"):
            return _explain_nested(op, p, result, profile, what, fmt, ftxt)
        if p.get("group_by") and op == "aggregate":
            gb = p["group_by"]
            shown = rows[:12]
            items = "; ".join(
                f"{r[gb]}: {fmt_number(r['value'], fmt)}"
                + (f" ({r['share_pct']:.1f}%)" if r.get("share_pct") is not None else "") for r in shown)
            more = (f" (top {len(shown)} of {result.get('groups_total')} shown)"
                    if result.get("groups_total") and result["groups_total"] > len(shown) else "")
            lead = f"{rows[0][gb]} is highest" if len(rows) > 1 and p.get("order") != "asc" else ""
            return (f"{what[0].upper() + what[1:]} by {_label(gb, profile)}{ftxt}: {items}.{more}"
                    + (f" {lead}." if lead else ""))
        if p.get("group_by"):
            gb = p["group_by"]
            first = rows[0]
            direction = "lowest" if p.get("order") == "asc" else "highest"
            share = f", {first['share_pct']:.1f}% of the total" if first.get("share_pct") is not None else ""
            rest = "; ".join(f"{r[gb]}: {fmt_number(r['value'], fmt)}" for r in rows[1:5])
            return (f"{first[gb]} has the {direction} {what} by {_label(gb, profile)}: "
                    f"{fmt_number(first['value'], fmt)}{share}{ftxt}."
                    + (f" Next: {rest}." if rest else "")
                    + (f" ({result.get('groups_total')} groups in total.)" if result.get("groups_total") else ""))
        return f"The {what} is {fmt_number(rows[0]['value'], fmt)}{ftxt}, based on {fmt_number(rows[0].get('n'), 'integer')} rows."
    if op == "time_series":
        fmt = _fmt_for(p.get("measure"), p.get("agg"), profile)
        vals = [r for r in rows if r["value"] is not None]
        if len(vals) < 2:
            return f"Only {len(vals)} {p['granularity']} of data is available{ftxt}, so no trend can be described."
        best = max(vals, key=lambda r: r["value"])
        worst = min(vals, key=lambda r: r["value"])
        first, last = vals[0], vals[-1]
        ch = (last["value"] - first["value"]) / abs(first["value"]) * 100 if first["value"] else None
        what = f"{AGG_TEXT[p['agg']]} {_label(p.get('measure'), profile)}" if p.get("measure") else "record count"
        return (f"{what[0].upper() + what[1:]} by {p['granularity']}{ftxt}: {len(vals)} periods from {first['period']} to {last['period']}. "
                f"It went from {fmt_number(first['value'], fmt)} to {fmt_number(last['value'], fmt)}"
                + (f" ({ch:+.1f}%)" if ch is not None else "")
                + f". Highest: {best['period']} ({fmt_number(best['value'], fmt)}); lowest: {worst['period']} ({fmt_number(worst['value'], fmt)})."
                + _change_summary(vals, p["granularity"]))
    if op == "compare_groups":
        fmt = _fmt_for(p.get("measure"), p.get("agg"), profile)
        gb = p["group_by"]
        what = f"{AGG_TEXT[p['agg']]} {_label(p.get('measure'), profile)}" if p.get("measure") else "record count"
        parts = [f"{r[gb]}: {fmt_number(r['value'], fmt)} ({fmt_number(r['records'], 'integer')} rows)" for r in rows]
        txt = f"Comparison of {what}{ftxt} — " + "; ".join(parts) + "."
        if len(rows) >= 2 and rows[1]["value"]:
            diff = (rows[0]["value"] - rows[1]["value"]) / abs(rows[1]["value"]) * 100
            txt += f" {rows[0][gb]} is {diff:.1f}% higher than {rows[1][gb]}."
        missing = set(v.lower() for v in p["values"]) - {str(r[gb]).lower() for r in rows}
        if missing:
            txt += f" No rows found for: {', '.join(sorted(missing))}."
        return txt
    if op == "correlation":
        r, n = rows[0].get("r"), rows[0].get("n")
        if r is None:
            return "Correlation could not be computed (not enough paired numeric values or no variance)."
        strength = "very strong" if abs(r) >= .8 else "strong" if abs(r) >= .6 else "moderate" if abs(r) >= .4 else "weak"
        return (f"The Pearson correlation between {_label(p['column_a'], profile)} and {_label(p['column_b'], profile)} "
                f"is {r:.2f} ({strength}, {'positive' if r > 0 else 'negative'}; n = {n}){ftxt}. "
                "Correlation indicates association, not causation.")
    if op == "count_rows":
        n, total = rows[0]["value"], result.get("total")
        if plan.filters and total:
            return (f"{fmt_number(n, 'integer')} of {fmt_number(total, 'integer')} rows match{ftxt} "
                    f"({n / total * 100:.1f}% of all rows).")
        return f"There are {fmt_number(n, 'integer')} rows{ftxt}."
    if op == "distribution":
        if "shape" in result:
            return f"The distribution of {_label(p['column'], profile)} is {result['shape']}{ftxt}; the histogram bins are shown below."
        top = rows[0]
        return (f"The most common {_label(p['column'], profile)} value is {top['value']} ({fmt_number(top['count'], 'integer')} rows){ftxt}. "
                f"{len(rows)} values are shown.")
    if op == "describe":
        return "Summary statistics" + (f" for {_label(p.get('column'), profile)}" if p.get("column") else " for the dataset") + f"{ftxt}: " + \
            ", ".join(f"{r['metric']} = {fmt_number(r['value']) if isinstance(r['value'], (int, float)) else r['value']}" for r in rows) + "."
    if op == "missing_values":
        top = rows[:3]
        return "Columns with missing values: " + "; ".join(f"{r['column']} ({r['missing_pct']}%)" for r in top) + \
            ("." if len(rows) <= 3 else f", and {len(rows) - 3} more.")
    if op == "anomalies":
        return (f"{len(rows)} potential statistical anomalies are listed (most severe first). "
                "They are unusual relative to the data, not confirmed problems.")
    return "Here is the result."


def chart_for(plan: Q.Plan, result: dict, profile: dict) -> dict | None:
    rows, p = result.get("rows", []), plan.params
    if not rows:
        return None
    if result.get("nested"):
        pn, cn = p["group_by"], p["subgroup_by"]
        single = len({r[pn] for r in rows}) == 1
        return {"type": "bar", "title": None,
                "x": {"field": "x", "label": _label(cn, profile) if single else f"{_label(cn, profile)} ({_label(pn, profile)})"},
                "y": [{"field": "value", "label": "Value", "format": _fmt_for(p.get("measure"), p.get("agg", "sum"), profile)}],
                "series": [], "data": [{"x": str(r[cn]) if single else f"{r[cn]} ({r[pn]})", "value": r["value"]} for r in rows]}
    if plan.operation in ("aggregate", "top_n", "compare_groups") and p.get("group_by"):
        gb = p["group_by"]
        return {"type": "bar", "title": None, "x": {"field": "x", "label": _label(gb, profile)},
                "y": [{"field": "value", "label": "Value", "format": _fmt_for(p.get("measure"), p.get("agg", "sum"), profile)}],
                "series": [], "data": [{"x": str(r[gb]), "value": r["value"]} for r in rows]}
    if plan.operation == "time_series":
        return {"type": "line", "title": None, "x": {"field": "x", "label": "Period"},
                "y": [{"field": "value", "label": "Value", "format": _fmt_for(p.get("measure"), p.get("agg"), profile)}],
                "series": [], "data": [{"x": r["period"], "value": r["value"]} for r in rows]}
    if plan.operation == "distribution":
        key = "bin" if "bin" in rows[0] else "value"
        return {"type": "bar", "title": None, "x": {"field": "x", "label": _label(p["column"], profile)},
                "y": [{"field": "value", "label": "Count", "format": "integer"}], "series": [],
                "data": [{"x": str(r[key]), "value": r["count"]} for r in rows]}
    return None


SUGGESTIONS = [
    "Which {dim} has the highest {measure}?",
    "Show {measure} trend over time",
    "What is the average {measure} by {dim}?",
    "Are there any anomalies?",
    "Which columns have missing values?",
]


def _soft_lower(label: str) -> str:
    """Lower-case words for a sentence, keeping acronyms and units ("Revenue INR" -> "revenue INR")."""
    return " ".join(w if w.isupper() and len(w) > 1 else w.lower() for w in label.split())


def suggestions(profile: dict) -> list[str]:
    ms, dims = P.measures(profile), P.dimensions(profile)
    m = _soft_lower(ms[0]["label"]) if ms else "records"
    d = _soft_lower(dims[0]["label"]) if dims else "category"
    out = [s.format(dim=d, measure=m) for s in SUGGESTIONS]
    if not P.date_columns(profile):
        out = [s for s in out if "trend" not in s]
    return out


def _value_label(plan: Q.Plan, profile: dict) -> str | None:
    p = plan.params
    if plan.operation not in ("aggregate", "top_n", "time_series", "compare_groups"):
        return None
    agg = p.get("agg", "sum")
    if not p.get("measure"):
        return "Rows" if agg == "count" else None
    text = f"{AGG_TEXT[agg]} {_label(p['measure'], profile)}"
    return text[0].upper() + text[1:]


def _add_missing_subgroup(raw_plan: dict, question: str, profile: dict, df, context: dict | None) -> None:
    """The model sometimes keeps only one of two dimensions ("most profitable region and city");
    when the rules see both, keep the model's plan and add the second level."""
    params = raw_plan.get("params") or {}
    if raw_plan.get("operation") not in ("aggregate", "top_n") or not params.get("group_by") or params.get("subgroup_by"):
        return
    ruled = rule_plan(question, profile, df, context)
    rp = ruled.get("params") or {}
    pair = {rp.get("group_by"), rp.get("subgroup_by")}
    if rp.get("subgroup_by") and params["group_by"] in pair:
        params["subgroup_by"] = next(c for c in pair if c != params["group_by"])


def answer(question: str, profile: dict, df, analytics: dict | None, context: dict | None, *, allow_llm: bool) -> dict:
    planner = "rules"
    raw_plan = None
    fallback = None
    if allow_llm:
        try:
            raw_plan = llm_plan(question, profile, context, df)
            Q.validate_plan(raw_plan, profile)  # reject early so we can fall back
            planner = "llm"
            _add_missing_subgroup(raw_plan, question, profile, df, context)
            if raw_plan.get("operation") == "unsupported":
                ruled = rule_plan(question, profile, df, context)
                if ruled.get("operation") != "unsupported":
                    raw_plan, planner = ruled, "rules"
                    fallback = "The language model could not map this question; the rule-based planner did."
        except (LLMError, ValidationFailed) as exc:
            fallback = f"LLM plan rejected ({str(exc)[:120]}); used rule-based planner."
            raw_plan = None
    if raw_plan is None:
        raw_plan = rule_plan(question, profile, df, context)
    note = _fix_non_additive(raw_plan, profile)
    if note:
        fallback = f"{fallback} {note}" if fallback else note
    plan = Q.validate_plan(raw_plan, profile)
    result = Q.execute(plan, df, profile, analytics)
    vl = _value_label(plan, profile)
    if vl:
        result["value_label"] = vl  # the table header names the measure ("Total Profit"), not just "value"
    text = explain(plan, result, profile)
    method = method_text(plan, profile)
    if method and (_asks_for_method(question) or plan.operation == "time_series"):
        text = f"{text}\n\nHow it is calculated: {method}"
    chart = chart_for(plan, result, profile)
    if chart and vl and chart.get("y"):
        chart["y"][0]["label"] = vl
    return {
        "answer": text,
        "plan": plan.model_dump(),
        "planner": planner,
        "planner_note": fallback,
        "result": result,
        "chart": chart,
        "suggestions": suggestions(profile),
    }
