import pytest
"""Insights (rule-based fallback + LLM validation/grounding) and Chat With Your Data."""

from app.ai.insight_agent import _evidence_numbers, check_grounding
from app.ai.llm_provider import LLMError, LLMProvider, set_provider_override
from tests.conftest import upload_sample


class FakeProvider(LLMProvider):
    name = "fake"

    def __init__(self, response):
        self.response = response
        self.calls = []

    def complete_json(self, system, user, *, max_tokens=1500, timeout=None):
        self.calls.append((system, user))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response(user) if callable(self.response) else self.response


def test_rule_based_insights_without_llm(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    r = client.post(f"/api/v1/insights/{ds['id']}/generate", headers=user["headers"], json={})
    assert r.status_code == 200
    body = r.json()
    assert body["source"] == "rules"
    types = {i["type"] for i in body["items"]}
    assert {"executive_summary", "key_finding", "recommendation", "caveat"} <= types
    assert any("duplicate" in i["text"] for i in body["items"] if i["type"] == "recommendation")
    again = client.get(f"/api/v1/insights/{ds['id']}", headers=user["headers"]).json()
    assert again["generation_id"] == body["generation_id"]


def test_llm_not_used_without_consent(client, user):
    fake = FakeProvider({"executive_summary": "x" * 20})
    set_provider_override(fake)
    ds = upload_sample(client, user["headers"], "sales.csv")
    body = client.post(f"/api/v1/insights/{ds['id']}/generate", headers=user["headers"], json={}).json()
    assert body["source"] == "rules" and fake.calls == []


def _consent(client, user):
    client.patch("/api/v1/users/me", headers=user["headers"], json={"llm_consent": True})


def test_llm_insights_validated_and_grounded(client, user):
    def respond(prompt):
        import json
        import re

        evidence = json.loads(re.search(r"EVIDENCE.*?:\n(.*)\n\nWrite", prompt, re.S).group(1))
        total = next(k for k in evidence["kpis"] if k["id"] == "sum_Revenue")["value"]
        return {
            "executive_summary": f"Total revenue is {total:,.0f} across the dataset.",
            "key_findings": [
                {"text": f"Revenue totals {total:,.2f}.", "evidence": ["sum_Revenue"]},
                {"text": "Revenue will grow 487% next year.", "evidence": ["sum_Revenue"]},  # invented number
            ],
            "recommendations": [{"text": "Review the largest outliers.", "evidence": ["anom_1", "made_up_id"]}],
            "caveats": ["Correlation is not causation."],
        }

    fake = FakeProvider(respond)
    set_provider_override(fake)
    _consent(client, user)
    ds = upload_sample(client, user["headers"], "sales.csv")
    body = client.post(f"/api/v1/insights/{ds['id']}/generate", headers=user["headers"], json={}).json()
    assert body["source"] == "llm:fake"
    texts = [i["text"] for i in body["items"]]
    assert not any("487%" in t for t in texts)
    assert body["validation"]["statements_rejected"] == 1
    rec = next(i for i in body["items"] if i["type"] == "recommendation")
    assert rec["evidence"] == ["anom_1"]
    # Only aggregate evidence is sent: no raw order ids / row payloads.
    prompt = fake.calls[0][1]
    assert "ORD-10050" not in prompt and "C0001" not in prompt


def test_llm_invalid_schema_falls_back(client, user):
    set_provider_override(FakeProvider({"summary": "wrong shape"}))
    _consent(client, user)
    ds = upload_sample(client, user["headers"], "sales.csv")
    body = client.post(f"/api/v1/insights/{ds['id']}/generate", headers=user["headers"], json={}).json()
    assert body["source"] == "rules" and "schema" in body["fallback_reason"]


def test_llm_hallucinated_summary_falls_back(client, user):
    set_provider_override(FakeProvider({"executive_summary": "Revenue reached 123,456,789 this year, a record."}))
    _consent(client, user)
    ds = upload_sample(client, user["headers"], "sales.csv")
    body = client.post(f"/api/v1/insights/{ds['id']}/generate", headers=user["headers"], json={}).json()
    assert body["source"] == "rules"


def test_llm_errors_fall_back(client, user):
    set_provider_override(FakeProvider(LLMError("boom")))
    _consent(client, user)
    ds = upload_sample(client, user["headers"], "sales.csv")
    body = client.post(f"/api/v1/insights/{ds['id']}/generate", headers=user["headers"], json={}).json()
    assert body["source"] == "rules"


def test_grounding_checker():
    pool = _evidence_numbers({"total": 978149.4, "share": 69.0, "rate": 0.1636, "n": 12})
    assert check_grounding("Revenue was 978,149 and Laptop had 69% share.", pool) == []
    assert check_grounding("Revenue was $978.1K.", pool) == []
    assert check_grounding("Attrition is 16.4%.", pool) == []  # ratio -> percent
    assert check_grounding("Top 3 regions.", pool) == []
    assert check_grounding("Revenue will reach 2,500,000.", pool) == [2500000.0]


# ----------------------------------------------------------------------------- chat

def _ask(client, user, ds_id, q, session=None):
    r = client.post(f"/api/v1/chat/{ds_id}", headers=user["headers"], json={"question": q, "session_id": session})
    assert r.status_code == 200, r.text
    return r.json()


def test_chat_operations(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    r = _ask(client, user, ds["id"], "Which product generated the highest sales?")
    assert r["plan"]["operation"] == "top_n" and r["plan"]["params"]["group_by"] == "Product"
    assert r["answer"].startswith("Laptop") and r["chart"]["type"] == "bar"
    r = _ask(client, user, ds["id"], "Show monthly revenue trends")
    assert r["plan"]["operation"] == "time_series" and r["plan"]["params"]["granularity"] == "month"
    assert len(r["result"]["rows"]) == 18
    r = _ask(client, user, ds["id"], "Compare North and South revenue")
    assert r["plan"]["operation"] == "compare_groups" and len(r["result"]["rows"]) == 2
    r = _ask(client, user, ds["id"], "total revenue in West")
    assert r["plan"]["filters"][0]["value"] == "West" and abs(r["result"]["rows"][0]["value"] - 157046) < 1
    r = _ask(client, user, ds["id"], "how many unique customers")
    assert r["result"]["rows"][0]["value"] == 173
    r = _ask(client, user, ds["id"], "correlation between revenue and cost")
    assert r["result"]["rows"][0]["r"] > 0.9


def test_chat_follow_up_context(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    first = _ask(client, user, ds["id"], "Show monthly revenue trends")
    r = _ask(client, user, ds["id"], "what about by quarter?", first["session_id"])
    assert r["plan"]["operation"] == "time_series" and r["plan"]["params"]["granularity"] == "quarter"
    r = _ask(client, user, ds["id"], "and for West", first["session_id"])
    assert r["plan"]["operation"] == "time_series" and r["plan"]["filters"][0]["value"] == "West"
    hist = client.get(f"/api/v1/chat/{ds['id']}/history", headers=user["headers"],
                      params={"session_id": first["session_id"]}).json()
    assert len(hist["messages"]) == 6


def test_chat_injection_and_unsupported(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    r = _ask(client, user, ds["id"], 'revenue"; DROP TABLE data; SELECT * FROM read_csv(\'/etc/passwd\') --')
    assert r["plan"]["operation"] in ("aggregate", "describe", "top_n")
    r = _ask(client, user, ds["id"], "what is the meaning of life?")
    assert r["plan"]["operation"] == "unsupported"
    # Dataset still intact after the "injection".
    assert client.get(f"/api/v1/datasets/{ds['id']}/preview", headers=user["headers"]).status_code == 200


def test_llm_chat_plan_is_validated(client, user):
    _consent(client, user)
    # LLM proposes a column that does not exist -> rejected -> rule planner used.
    set_provider_override(FakeProvider({"operation": "aggregate", "params": {"measure": "secret_col", "agg": "sum"}}))
    ds = upload_sample(client, user["headers"], "sales.csv")
    r = _ask(client, user, ds["id"], "total revenue")
    assert r["planner"] == "rules" and r["planner_note"]
    # LLM proposes raw SQL as an operation -> rejected.
    set_provider_override(FakeProvider({"operation": "sql", "params": {"query": "DROP TABLE data"}}))
    r = _ask(client, user, ds["id"], "total revenue")
    assert r["planner"] == "rules"
    # A valid LLM plan is executed deterministically.
    set_provider_override(FakeProvider({"operation": "top_n", "params": {"group_by": "Region", "measure": "Revenue",
                                                                         "agg": "sum", "limit": 2}}))
    r = _ask(client, user, ds["id"], "best regions?")
    assert r["planner"] == "llm" and len(r["result"]["rows"]) == 2


def test_query_engine_blocks_file_access():
    import duckdb
    import pandas as pd
    import pytest

    from app.services.query_engine import _Runner

    df = pd.DataFrame({"a": [1, 2]})
    prof = {"columns": [{"name": "a", "detected_type": "numeric"}]}
    r = _Runner(df, prof)
    try:
        with pytest.raises(Exception):
            r.con.execute("SELECT * FROM read_csv('pyproject.toml')").fetchall()
        with pytest.raises(duckdb.Error):
            r.con.execute("SET enable_external_access=true")
    finally:
        r.close()


def test_chat_prefers_longest_column_match():
    """'customer segment' must resolve to Customer_Segment, not also Customer_ID (shorter, overlapping match)."""
    from app.ai.data_chat_agent import _Matcher

    profile = {"columns": [
        {"name": "Customer_ID", "detected_type": "categorical", "semantic_hints": ["customer"]},
        {"name": "Customer_Segment", "detected_type": "categorical", "semantic_hints": ["customer"]},
        {"name": "Revenue_INR", "detected_type": "numeric", "semantic_hints": ["revenue"]},
    ]}
    cols = _Matcher(profile).columns_in("Which customer segment has the highest revenue inr?")
    assert cols == ["Customer_Segment", "Revenue_INR"]


def test_llm_budget_caps_requests_and_pauses_after_429():
    from app.ai.llm_provider import LLMBudget, LLMError

    b = LLMBudget(per_minute=2, per_day=100)
    b.take()
    b.take()
    with pytest.raises(LLMError, match="per-minute"):
        b.take()
    b2 = LLMBudget(per_minute=0, per_day=1)
    b2.take()
    with pytest.raises(LLMError, match="daily"):
        b2.take()
    b3 = LLMBudget(per_minute=10, per_day=10)
    b3.pause(60)
    with pytest.raises(LLMError, match="paused"):
        b3.take()


def _segment_sales_csv():
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(7)
    n = 240
    df = pd.DataFrame({
        "Order_ID": [f"ORD-{10000 + i}" for i in range(n)],
        "Order_Date": pd.date_range("2025-01-01", periods=n, freq="36h").strftime("%Y-%m-%d"),
        "Customer_ID": [f"CUST-{1000 + i % 60}" for i in range(n)],
        "Customer_Segment": rng.choice(["Enterprise", "Consumer", "Small Business"], n),
        "Product": rng.choice(["Laptop Pro 14", "Smartphone X", "Desk Lamp", "Office Chair"], n),
        "Category": rng.choice(["Electronics", "Furniture", "Accessories"], n),
        "Quantity": rng.integers(1, 6, n),
        "Discount_Percent": rng.choice([0, 5, 10, 15], n),
        "Revenue_INR": rng.uniform(1000, 90000, n).round(2),
        "Payment_Method": rng.choice(["UPI", "Credit Card", "Net Banking"], n, p=[.5, .3, .2]),
        "Order_Status": rng.choice(["Completed", "Cancelled", "Pending"], n, p=[.7, .2, .1]),
    })
    return df


def test_chat_understands_common_phrasings(client, user):
    """Regression set from real user questions: breakdown phrasings, entity counts, frequency, dates, shares."""
    from tests.conftest import csv_bytes, upload

    df = _segment_sales_csv()
    r = upload(client, user["headers"], "segments.csv", csv_bytes(df))
    assert r.status_code == 201, r.text
    ds_id = r.json()["dataset"]["id"]

    by_seg = df.groupby("Customer_Segment")["Revenue_INR"].sum()
    for q in ("give me the revenue based on different customer segments", "segment wise revenue",
              "revenue by customer segment"):
        a = _ask(client, user, ds_id, q)
        assert a["plan"]["params"].get("group_by") == "Customer_Segment", (q, a["plan"])
        got = {row["Customer_Segment"]: row["value"] for row in a["result"]["rows"]}
        assert got == pytest.approx(by_seg.to_dict()), q
        assert "Enterprise" in a["answer"] and "Consumer" in a["answer"]

    a = _ask(client, user, ds_id, "what is the revenue breakdown of product categories")
    assert a["plan"]["params"]["group_by"] == "Category"

    a = _ask(client, user, ds_id, "average discount by region")  # no Region: must not silently use revenue
    assert a["plan"]["params"].get("measure") != "Revenue_INR"

    a = _ask(client, user, ds_id, "how many customers are there")
    assert a["result"]["rows"][0]["value"] == df["Customer_ID"].nunique()

    a = _ask(client, user, ds_id, "which payment method is most used")
    assert a["plan"]["params"]["measure"] is None and a["answer"].startswith("UPI")

    a = _ask(client, user, ds_id, "revenue in march 2025")
    march = df[df["Order_Date"].str.startswith("2025-03")]["Revenue_INR"].sum()
    assert a["result"]["rows"][0]["value"] == pytest.approx(march)

    a = _ask(client, user, ds_id, "what percentage of orders were cancelled")
    share = (df["Order_Status"] == "Cancelled").mean() * 100
    assert f"{share:.1f}%" in a["answer"]

    a = _ask(client, user, ds_id, "what is the total discount given")  # a percentage is averaged, not summed
    assert a["plan"]["params"]["agg"] == "mean" and a["planner_note"]

    a = _ask(client, user, ds_id, "average revenue of laptops")
    assert {"column": "Product", "op": "eq", "value": "Laptop Pro 14"} in a["plan"]["filters"]


def test_formula_question_answered_even_if_llm_says_unsupported(client, user):
    _consent(client, user)
    set_provider_override(FakeProvider({"operation": "unsupported", "params": {"reason": "cannot calculate formulas"}}))
    ds = upload_sample(client, user["headers"], "sales.csv")
    r = _ask(client, user, ds["id"], "what is the formula to calculate the change percentage in the revenue on a monthly basis")
    assert r["plan"]["operation"] == "time_series" and r["plan"]["params"]["granularity"] == "month"
    assert "Change % = (month value − previous month value) ÷ previous month value × 100" in r["answer"]
    assert "Month-over-month change" in r["answer"]
    rows = r["result"]["rows"]
    expected = round((rows[1]["value"] - rows[0]["value"]) / rows[0]["value"] * 100, 2)
    assert rows[1]["change_pct"] == pytest.approx(expected, abs=0.01)


def test_chat_two_level_grouping(client, user):
    """"Most profitable region and city": the top region, then the top cities inside it, checked by pandas."""
    import numpy as np
    import pandas as pd
    from tests.conftest import csv_bytes, upload

    rng = np.random.default_rng(3)
    n = 400
    region_of = {"Los Angeles": "West", "Seattle": "West", "Denver": "West", "New York City": "East",
                 "Boston": "East", "Houston": "Central", "Chicago": "Central", "Miami": "South", "Atlanta": "South"}
    cities = rng.choice(list(region_of), n)
    df = pd.DataFrame({"Order_ID": [f"O-{i}" for i in range(n)], "City": cities,
                       "Region": [region_of[c] for c in cities],
                       "Category": rng.choice(["Furniture", "Technology", "Office Supplies"], n),
                       "Sales": rng.uniform(10, 900, n).round(2), "Profit": rng.normal(40, 60, n).round(2)})
    r = upload(client, user["headers"], "superstore.csv", csv_bytes(df))
    assert r.status_code == 201, r.text
    ds_id = r.json()["dataset"]["id"]

    by_region = df.groupby("Region")["Profit"].sum().sort_values(ascending=False)
    top_region = by_region.index[0]
    in_top = df[df["Region"] == top_region].groupby("City")["Profit"].sum().sort_values(ascending=False)

    for q in ("which is the most profitable region and city", "most profitable city and region"):
        a = _ask(client, user, ds_id, q)
        p = a["plan"]["params"]
        assert (p["group_by"], p["subgroup_by"], p["measure"]) == ("Region", "City", "Profit"), (q, p)
        rows = a["result"]["rows"]
        assert {row["Region"] for row in rows} == {top_region}
        assert [row["City"] for row in rows] == list(in_top.index[:5])
        assert rows[0]["value"] == pytest.approx(in_top.iloc[0])
        assert rows[0]["Region total"] == pytest.approx(by_region.iloc[0])
        assert f"Within {top_region}" in a["answer"] and in_top.index[0] in a["answer"]

    # "top city in each region": every region, with its own best city.
    a = _ask(client, user, ds_id, "top city in each region by sales")
    rows = a["result"]["rows"]
    best = df.groupby(["Region", "City"])["Sales"].sum().reset_index().sort_values("Sales").groupby("Region").tail(1)
    assert {(r["Region"], r["City"]) for r in rows} == set(zip(best["Region"], best["City"]))

    # Breakdown by two categories: every pair, each level summed from the raw rows.
    a = _ask(client, user, ds_id, "sales by region and category")
    pairs = df.groupby(["Region", "Category"])["Sales"].sum()
    got = {(r["Region"], r["Category"]): r["value"] for r in a["result"]["rows"]}
    assert got == pytest.approx(pairs.to_dict())

    # An LLM plan that keeps only one of the two dimensions gets the second added.
    class OneLevel(LLMProvider):
        name = "fake"

        def complete_json(self, system, user, *, max_tokens=1500, timeout=None):
            return {"operation": "top_n", "params": {"measure": "Profit", "agg": "sum", "group_by": "Region",
                                                     "order": "desc", "limit": 1}, "filters": []}

    _consent(client, user)
    set_provider_override(OneLevel())
    try:
        a = _ask(client, user, ds_id, "which is the most profitable region and city")
    finally:
        set_provider_override(None)
    assert a["planner"] == "llm" and a["plan"]["params"]["subgroup_by"] == "City"
    assert a["result"]["rows"][0]["City"] == in_top.index[0]
