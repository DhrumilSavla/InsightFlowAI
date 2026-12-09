import pandas as pd

from app.services import data_loader, data_profiler
from tests.conftest import csv_bytes, upload, upload_sample


def _profile(df):
    return data_profiler.profile_dataframe(data_loader.infer_and_coerce_types(data_loader.sanitize_frame(df)))


def test_type_detection_all_kinds():
    n = 40
    df = pd.DataFrame({
        "customer_id": [f"CUST-{i:04d}" for i in range(n)],
        "amount": [float(i) * 1.5 for i in range(n)],
        "segment": ["A", "B", "C", "D"] * 10,
        "signup_date": pd.date_range("2024-01-01", periods=n).strftime("%Y-%m-%d"),
        "active": ["yes", "no"] * 20,
        "flag01": [0, 1] * 20,
        "notes": ["This is a long free-text comment about the customer number %d and more words" % i for i in range(n)],
        "year": [2020 + (i % 4) for i in range(n)],
        "row_id": list(range(1, n + 1)),
    })
    types = {c["name"]: c["detected_type"] for c in _profile(df)["columns"]}
    assert types == {
        "customer_id": "identifier", "amount": "numeric", "segment": "categorical", "signup_date": "datetime",
        "active": "boolean", "flag01": "boolean", "notes": "text", "year": "categorical", "row_id": "identifier",
    }


def test_profile_metrics_missing_duplicates_and_summaries():
    df = pd.DataFrame({"a": [1, 2, None, 4, 4], "b": ["x", "y", "y", None, None], "d": ["2024-01-01", "2024-02-01", "2024-03-01", "2024-04-01", "2024-04-01"]})
    df = pd.concat([df, df.iloc[[3]]], ignore_index=True)  # one exact duplicate
    p = _profile(df)
    assert p["row_count"] == 6 and p["column_count"] == 3
    assert p["duplicate_rows"] == 2  # rows 3/4 are equal, plus the appended copy
    cols = {c["name"]: c for c in p["columns"]}
    assert cols["a"]["missing_count"] == 1
    num = cols["a"]["numeric"]
    for k in ("mean", "median", "min", "max", "std", "variance", "q1", "q3"):
        assert k in num
    assert cols["b"]["categorical"]["top_values"][0]["value"] == "y"
    assert cols["d"]["datetime"]["min"].startswith("2024-01-01")
    assert cols["d"]["datetime"]["recommended_granularity"] in ("week", "month")


def test_profile_endpoint_and_inconsistent_categories(client, user):
    ds = upload_sample(client, user["headers"], "inventory.csv")
    prof = client.get(f"/api/v1/datasets/{ds['id']}/profile", headers=user["headers"]).json()
    cols = {c["name"]: c for c in prof["columns"]}
    assert cols["Category"].get("inconsistent_categories")
    assert cols["Unit Cost"].get("numeric_like_text") is True
    sugg = client.get(f"/api/v1/datasets/{ds['id']}/clean/suggestions", headers=user["headers"]).json()["suggestions"]
    ops = {(s["op"], s.get("column")) for s in sugg}
    assert ("convert_type", "Unit Cost") in ops and ("standardize_categories", "Category") in ops


def test_cleaning_preserves_original_and_records_history(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    h = user["headers"]
    ops = [
        {"op": "drop_duplicates"},
        {"op": "fill_missing", "columns": ["Channel"], "strategy": "constant", "value": "Unknown"},
        {"op": "handle_outliers", "column": "Revenue", "method": "iqr", "action": "flag"},
    ]
    r = client.post(f"/api/v1/datasets/{ds['id']}/clean", headers=h, json={"operations": ops})
    assert r.status_code == 200, r.text
    s = r.json()["summary"]
    assert s["rows_before"] == 603 and s["rows_after"] == 600
    assert s["steps"][1]["result"]["values_filled"]["Channel"] == 12
    assert s["steps"][2]["result"]["outliers"] > 0
    assert r.json()["dataset"]["has_cleaned_version"] is True

    cleaned = client.get(f"/api/v1/datasets/{ds['id']}/preview?limit=500&version=cleaned", headers=h).json()
    original = client.get(f"/api/v1/datasets/{ds['id']}/preview?limit=500&version=original", headers=h).json()
    assert cleaned["total_rows"] == 600 and original["total_rows"] == 603
    assert "Revenue_is_outlier" in [c["name"] for c in cleaned["columns"]]
    assert "Revenue_is_outlier" not in [c["name"] for c in original["columns"]]

    hist = client.get(f"/api/v1/datasets/{ds['id']}/clean/history", headers=h).json()["history"]
    assert len(hist) == 1 and hist[0]["operations"][0]["op"] == "drop_duplicates"

    # Reset discards the cleaned copy.
    r = client.post(f"/api/v1/datasets/{ds['id']}/clean/reset", headers=h)
    assert r.json()["dataset"]["has_cleaned_version"] is False
    assert client.get(f"/api/v1/datasets/{ds['id']}", headers=h).json()["row_count"] == 603


def test_type_conversion_currency_text(client, user):
    ds = upload_sample(client, user["headers"], "inventory.csv")
    r = client.post(f"/api/v1/datasets/{ds['id']}/clean", headers=user["headers"], json={"operations": [
        {"op": "convert_type", "column": "Unit Cost", "to": "numeric"},
        {"op": "standardize_categories", "columns": ["Category"], "case": "title"},
        {"op": "normalize_column_names"},
    ]})
    assert r.status_code == 200, r.text
    prof = r.json()["profile"]
    cols = {c["name"]: c for c in prof["columns"]}
    assert cols["unit_cost"]["detected_type"] == "numeric"
    assert r.json()["summary"]["steps"][0]["result"]["values_failed_to_convert"] == 0
    assert "Electronics" in [v["value"] for v in cols["category"]["categorical"]["top_values"]]
    assert not cols["category"].get("inconsistent_categories")


def test_cleaning_validation_errors(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    h = user["headers"]
    url = f"/api/v1/datasets/{ds['id']}/clean"
    assert client.post(url, headers=h, json={"operations": [{"op": "rm -rf"}]}).status_code == 422
    assert client.post(url, headers=h, json={"operations": [{"op": "drop_columns", "columns": ["Nope"]}]}).status_code == 422
    assert client.post(url, headers=h, json={"operations": [{"op": "fill_missing", "strategy": "magic"}]}).status_code == 422
    r = client.post(url, headers=h, json={"operations": [{"op": "drop_missing_rows", "how": "any",
                                                          "columns": ["Channel"]}, {"op": "handle_outliers", "column": "Region"}]})
    assert r.status_code == 422  # Region is not numeric


def test_cleaning_that_empties_dataset_is_refused(client, user):
    df = pd.DataFrame({"a": [None, None, 1.0], "b": ["x", "y", None]})
    r = upload(client, user["headers"], "sparse.csv", csv_bytes(df))
    ds_id = r.json()["dataset"]["id"]
    r = client.post(f"/api/v1/datasets/{ds_id}/clean", headers=user["headers"],
                    json={"operations": [{"op": "drop_missing_rows", "how": "any"}]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "empty_result"
