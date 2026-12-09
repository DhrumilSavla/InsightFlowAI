import json

import numpy as np
import pandas as pd

from app.services import analytics_engine, data_loader, data_profiler, kpi_engine
from tests.conftest import csv_bytes, upload, upload_sample


def _run(df):
    df = data_loader.infer_and_coerce_types(data_loader.sanitize_frame(df))
    prof = data_profiler.profile_dataframe(df)
    return analytics_engine.run_analytics(df, prof)


def _kpis(result):
    return {k["id"]: k for k in result["kpis"]}


def test_sales_domain(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    a = client.get(f"/api/v1/analytics/{ds['id']}/full", headers=user["headers"]).json()
    json.dumps(a)
    k = _kpis(a)
    assert k["sum_Revenue"]["status"] == "calculated" and k["sum_Revenue"]["format"] == "currency"
    assert k["per_Order ID_Revenue"]["name"] == "Average Order Value"
    assert abs(k["per_Order ID_Revenue"]["value"] - k["sum_Revenue"]["value"] / 600) < 0.01
    assert k["estimated_profit"]["status"] == "suggested" and k["estimated_profit"]["assumptions"]
    assert "avg_Unit Price" in k and "sum_Unit Price" not in k  # prices are not summed
    period = next(x for x in a["kpis"] if x["id"].startswith("period_"))
    assert period["comparison"]["previous_period"] and period["comparison"]["change_pct"] is not None
    types = [c["type"] for c in a["charts"]]
    assert "line" in types and "bar" in types
    for c in a["charts"]:
        for key in ("id", "type", "title", "x", "y", "data", "series", "meta"):
            assert key in c
        assert c["data"]
    for kpi in a["kpis"]:
        for key in ("name", "description", "formula", "required_columns", "value", "format", "confidence", "status"):
            assert key in kpi


def test_hr_domain(client, user):
    ds = upload_sample(client, user["headers"], "employees.xlsx")
    k = {x["id"]: x for x in client.get(f"/api/v1/analytics/{ds['id']}/kpis", headers=user["headers"]).json()["kpis"]}
    assert k["rate_Attrition"]["format"] == "percent" and 0 < k["rate_Attrition"]["value"] < 100
    assert k["sum_Salary"]["format"] == "currency"
    assert "sum_Performance Score" not in k  # scores are not summed
    charts = client.get(f"/api/v1/analytics/{ds['id']}/charts", headers=user["headers"]).json()["charts"]
    # Hire date is an attribute date: plot hires over time, not salary summed by hire date.
    line = next(c for c in charts if c["type"] == "line")
    assert line["y"][0]["aggregation"] == "count"


def test_marketing_domain(client, user):
    ds = upload_sample(client, user["headers"], "marketing.csv")
    k = {x["id"]: x for x in client.get(f"/api/v1/analytics/{ds['id']}/kpis", headers=user["headers"]).json()["kpis"]}
    assert {"conversion_rate", "ctr", "cost_per_conversion"} <= set(k)
    assert k["conversion_rate"]["format"] == "percent"


def test_inventory_domain(client, user):
    ds = upload_sample(client, user["headers"], "inventory.csv")
    k = {x["id"]: x for x in client.get(f"/api/v1/analytics/{ds['id']}/kpis", headers=user["headers"]).json()["kpis"]}
    assert k["items_below_reorder"]["status"] == "calculated"
    charts = client.get(f"/api/v1/analytics/{ds['id']}/charts", headers=user["headers"]).json()["charts"]
    for c in charts:
        if c["type"] == "line":
            assert c["y"][0]["aggregation"] != "sum"  # stock levels are never summed over time


def test_generic_dataset_without_measures():
    df = pd.DataFrame({"color": list("rgbrgbrgbr") * 3, "size": list("SMLSMLSMLS") * 3})
    a = _run(df)
    assert a["kpis"][0]["id"] == "total_records" and a["kpis"][0]["value"] == 30
    assert all(k["id"] != "sum_color" for k in a["kpis"])
    assert any(c["type"] == "bar" for c in a["charts"])


def test_zero_denominator_and_inventory_without_threshold():
    df = pd.DataFrame({"campaign": ["a", "b", "c"] * 4, "clicks": [0] * 12, "conversions": [0] * 12,
                       "stock": [5, 10, 0] * 4})
    k = _kpis(_run(df))
    assert k["conversion_rate"]["status"] == "unavailable" and k["conversion_rate"]["value"] is None
    assert "zero" in k["conversion_rate"]["reason"].lower()
    assert k["items_below_reorder"]["status"] == "suggested" and k["items_below_reorder"]["value"] is None


def test_nulls_invalid_dates_and_insufficient_data():
    df = pd.DataFrame({"date": ["2024-01-01", "not a date", None], "sales": [None, None, None], "region": ["a", None, "b"]})
    a = _run(df)
    json.dumps(a)
    assert a["kpis"][0]["value"] == 3
    single = _run(pd.DataFrame({"revenue": [100.0]}))
    assert _kpis(single)["sum_revenue"]["value"] == 100.0
    assert single["anomalies"]["total_detected"] == 0


def test_period_comparison_requires_two_periods():
    df = pd.DataFrame({"order date": pd.date_range("2024-03-01", periods=10).strftime("%Y-%m-%d"), "revenue": range(10)})
    a = _run(df)
    p = next(k for k in a["kpis"] if k["id"].startswith("period_"))
    assert p["comparison"] is not None  # 10 days -> daily granularity has >= 2 periods
    df2 = pd.DataFrame({"order date": ["2024-03-01"] * 5, "revenue": range(5)})
    p2 = next((k for k in _run(df2)["kpis"] if k["id"].startswith("period_")), None)
    assert p2 is None or p2["status"] == "unavailable"


def test_pie_not_recommended_with_negative_values():
    df = pd.DataFrame({"segment": ["a", "b", "c"] * 10, "profit": [-50, 20, 30] * 10})
    a = _run(df)
    assert not any(c["type"] in ("pie", "donut") and c["y"][0]["column"] == "profit" for c in a["charts"])


def test_anomalies_are_labelled_potential(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    an = client.get(f"/api/v1/analytics/{ds['id']}/anomalies", headers=user["headers"]).json()
    assert an["total_detected"] > 0
    assert "not confirmed" in an["disclaimer"]
    top = an["items"][0]
    for key in ("column", "record_reference", "observed_value", "method", "severity", "explanation"):
        assert key in top
    assert all(a["label"] == "Potential statistical anomaly" for a in an["items"])
    extreme = [a for a in an["items"] if a["column"] == "Revenue" and a["type"] == "outlier"]
    assert extreme and extreme[0]["record_reference"]["identifier"] == "ORD-10005"  # the injected extreme row
    assert all("error" not in a["explanation"].lower() or "verify" in a["explanation"].lower() for a in an["items"])


def test_time_series_spike_detection():
    rng = np.random.default_rng(1)
    dates = pd.date_range("2023-01-01", periods=24, freq="MS")
    vals = 1000 + rng.normal(0, 20, 24)
    vals[15] = 5000
    df = pd.DataFrame({"order date": dates.strftime("%Y-%m-%d"), "revenue": vals})
    an = _run(df)["anomalies"]["items"]
    assert any(a["type"] == "time_series_change" and a["record_reference"]["period"] == "2024-04" for a in an)


def test_filters(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    h = user["headers"]
    opts = client.get(f"/api/v1/analytics/{ds['id']}/filters", headers=h).json()["filters"]
    region = next(o for o in opts if o["column"] == "Region")
    assert set(region["values"]) == {"North", "South", "East", "West"}
    f = json.dumps([{"column": "Region", "op": "eq", "value": "West"}])
    k = client.get(f"/api/v1/analytics/{ds['id']}/kpis", params={"filters": f}, headers=h).json()
    assert k["row_count"] == 117
    none = json.dumps([{"column": "Region", "op": "eq", "value": "Atlantis"}])
    r = client.get(f"/api/v1/analytics/{ds['id']}/full", params={"filters": none}, headers=h).json()
    assert r["empty"] is True and r["row_count"] == 0
    bad = json.dumps([{"column": "nope", "op": "eq", "value": 1}])
    assert client.get(f"/api/v1/analytics/{ds['id']}/kpis", params={"filters": bad}, headers=h).status_code == 422
    dr = json.dumps([{"column": "Order Date", "op": "between", "value": ["2024-01-01", "2024-03-31"]}])
    assert client.get(f"/api/v1/analytics/{ds['id']}/kpis", params={"filters": dr}, headers=h).json()["row_count"] > 0


def test_generate_endpoint_background_task(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    r = client.post(f"/api/v1/analytics/{ds['id']}/generate", headers=user["headers"], json={"background": True})
    task = client.get(f"/api/v1/tasks/{r.json()['task_id']}/status", headers=user["headers"]).json()
    assert task["status"] == "COMPLETED" and task["result"]["kpis"] > 0


def test_same_engine_across_schemas_no_sales_assumption():
    df = pd.DataFrame({"sensor": ["s1", "s2", "s3"] * 20, "temperature": np.linspace(10, 30, 60)})
    k = _kpis(_run(df))
    assert "sum_temperature" not in k or k["sum_temperature"]["status"] == "suggested"
    assert k["avg_temperature"]["status"] == "calculated"
    assert not any("Revenue" in x["name"] or "Order" in x["name"] for x in k.values())


def test_kpi_engine_direct_safe_on_empty_numeric():
    df = pd.DataFrame({"amount": [None, None], "cat": ["a", "b"]})
    df["amount"] = df["amount"].astype(float)
    prof = data_profiler.profile_dataframe(df)
    out = kpi_engine.recommend_kpis(df, prof)
    assert any(k["status"] == "unavailable" for k in out)


def test_csv_upload_and_analytics_roundtrip(client, user):
    df = pd.DataFrame({"month": pd.date_range("2024-01-01", periods=12, freq="MS").strftime("%Y-%m-%d"),
                       "units": range(12), "region": ["a", "b"] * 6})
    r = upload(client, user["headers"], "small.csv", csv_bytes(df))
    a = client.get(f"/api/v1/analytics/{r.json()['dataset']['id']}/summary", headers=user["headers"]).json()
    assert a["dataset_overview"]["row_count"] == 12 and a["statistics"]["time_series"]
