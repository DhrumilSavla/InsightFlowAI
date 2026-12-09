"""Column-name semantics used for domain-aware (but not domain-hardcoded) recommendations.

Hints are derived from column-name tokens only and always carry a confidence below 1, because a
name alone never proves meaning. Engines use them to rank and phrase candidates, not to assume.
"""

import re

_TOKEN_RE = re.compile(r"[^\W_]+")


def tokens(name: str) -> list[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(name))  # camelCase -> camel Case
    return _TOKEN_RE.findall(s.lower())


def normalize(name: str) -> str:
    return " ".join(tokens(name))


# hint -> keywords (single tokens or multi-token phrases)
HINT_KEYWORDS: dict[str, set[str]] = {
    "currency": {"revenue", "sales", "amount", "price", "cost", "costs", "spend", "spent", "salary", "income",
                 "expense", "expenses", "profit", "budget", "fee", "fees", "payment", "paid", "gmv", "usd",
                 "eur", "inr", "gbp", "value", "total", "net", "gross", "margin_amount", "balance", "wage", "pay"},
    "quantity": {"qty", "quantity", "units", "unit", "count", "orders", "stock", "inventory", "volume",
                 "conversions", "clicks", "impressions", "visits", "sessions", "leads", "signups", "shipments",
                 "items", "headcount", "on_hand", "onhand", "sold"},
    "percentage": {"pct", "percent", "percentage", "rate", "ratio", "margin", "share", "ctr", "cvr"},
    "score": {"score", "rating", "nps", "satisfaction", "csat", "grade", "rank"},
    "duration": {"days", "hours", "minutes", "duration", "tenure", "lead_time", "leadtime", "age", "delay"},
    "unit_price": {"price", "rate", "unit_price", "unitprice"},
    "identifier": {"id", "uuid", "guid", "key", "code", "sku", "number", "no", "num", "ref", "reference", "invoice"},
    "date": {"date", "time", "timestamp", "day", "month", "created", "updated", "period", "at", "dt"},
    "year": {"year", "yr", "fy", "fiscal"},
    # entities / dimensions
    "customer": {"customer", "client", "buyer", "account", "user", "member", "subscriber"},
    "product": {"product", "item", "sku", "article", "model", "brand"},
    "order": {"order", "transaction", "invoice", "purchase", "sale", "booking"},
    "employee": {"employee", "staff", "worker", "emp", "personnel"},
    "region": {"region", "country", "state", "city", "territory", "zone", "location", "area", "market", "province"},
    "category": {"category", "type", "segment", "class", "group", "tier", "department", "dept", "channel",
                 "division", "team", "status", "carrier", "route", "warehouse", "source", "campaign"},
    "department": {"department", "dept", "division", "team"},
    "campaign": {"campaign", "ad", "adset", "creative"},
    # finance / marketing / hr specifics
    "revenue": {"revenue", "sales", "gmv", "income", "turnover"},
    "cost": {"cost", "costs", "expense", "expenses", "spend", "spent", "cogs"},
    "profit": {"profit", "earnings", "ebitda", "net_income"},
    "conversions": {"conversions", "conversion", "converted", "purchases", "signups", "leads"},
    "clicks": {"clicks", "click"},
    "impressions": {"impressions", "impression", "views", "reach"},
    "attrition": {"attrition", "churn", "churned", "left", "terminated", "resigned", "exited", "turnover_flag"},
    "stock": {"stock", "inventory", "on_hand", "onhand", "quantity_on_hand", "available"},
    "reorder": {"reorder", "threshold", "safety_stock", "min_stock", "reorder_level", "reorder_point"},
    "salary": {"salary", "wage", "compensation", "pay"},
    "delivery": {"delivery", "shipment", "shipping", "transit", "delivered"},
}

# Hints that make a numeric column "additive" (a sum is meaningful).
ADDITIVE_HINTS = {"currency", "quantity"}
# Hints that make summing meaningless; averages are preferred.
NON_ADDITIVE_HINTS = {"percentage", "score", "duration", "unit_price", "year"}


def semantic_hints(name: str) -> list[str]:
    toks = tokens(name)
    joined = "_".join(toks)
    found: list[str] = []
    for hint, words in HINT_KEYWORDS.items():
        for w in words:
            if ("_" in w and w in joined) or w in toks:
                found.append(hint)
                break
    # "unit price" style columns are prices, not totals.
    if "unit_price" in found and "total" in toks:
        found.remove("unit_price")
    if "price" in toks and "total" not in toks and "unit_price" not in found:
        found.append("unit_price")
    return found


def has_hint(column_profile: dict, hint: str) -> bool:
    return hint in column_profile.get("semantic_hints", [])


def humanize(name: str) -> str:
    t = tokens(name)
    if not t:
        return str(name)
    words = [w.upper() if w in {"id", "sku", "ctr", "nps", "gmv", "kpi", "usd", "eur", "inr", "gbp"} else w.capitalize() for w in t]
    return " ".join(words)
