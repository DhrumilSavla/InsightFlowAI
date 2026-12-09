import io

import pandas as pd

from app.core.config import settings
from tests.conftest import SAMPLES, csv_bytes, upload, upload_sample


def test_upload_csv_and_preview(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    assert ds["file_type"] == "csv" and ds["delimiter"] == "," and ds["row_count"] == 603
    r = client.get(f"/api/v1/datasets/{ds['id']}/preview?limit=10", headers=user["headers"])
    assert r.status_code == 200
    body = r.json()
    assert len(body["rows"]) == 10 and body["total_rows"] == 603
    types = {c["name"]: c["detected_type"] for c in body["columns"]}
    assert types["Order Date"] == "datetime" and types["Revenue"] == "numeric"


def test_csv_semicolon_cp1252(client, user):
    ds = upload_sample(client, user["headers"], "marketing.csv")
    assert ds["delimiter"] == ";"
    assert ds["encoding"].lower().replace("-", "").replace("_", "") in {"cp1252", "windows1252", "latin1", "iso88591"}
    prof = client.get(f"/api/v1/datasets/{ds['id']}/profile", headers=user["headers"]).json()
    names = [c["name"] for c in prof["columns"]]
    assert "Spend (€)" in names and "Région" in names
    assert {c["name"]: c["detected_type"] for c in prof["columns"]}["Date"] == "datetime"


def test_tab_delimited_utf16(client, user):
    df = pd.DataFrame({"name": ["a", "b", "c"], "value": [1, 2, 3]})
    raw = df.to_csv(index=False, sep="\t").encode("utf-16")
    r = upload(client, user["headers"], "tabs.csv", raw)
    assert r.status_code == 201, r.text
    ds = client.get(f"/api/v1/datasets/{r.json()['dataset']['id']}", headers=user["headers"]).json()
    assert ds["processing_status"] == "READY" and ds["delimiter"] == "\t" and ds["column_count"] == 2


def test_excel_multi_sheet_selection(client, user):
    r = upload(client, user["headers"], "employees.xlsx", (SAMPLES / "employees.xlsx").read_bytes())
    assert r.status_code == 201
    body = r.json()
    assert body["requires_sheet_selection"] is True
    ds_id = body["dataset"]["id"]
    assert body["dataset"]["processing_status"] == "AWAITING_SHEET_SELECTION"
    sheets = client.get(f"/api/v1/datasets/{ds_id}/sheets", headers=user["headers"]).json()
    assert sheets["sheets"] == ["Employees", "Summary"]
    # Analytics are refused until a sheet is chosen.
    assert client.get(f"/api/v1/analytics/{ds_id}/kpis", headers=user["headers"]).status_code == 422
    assert client.post(f"/api/v1/datasets/{ds_id}/select-sheet", headers=user["headers"],
                       json={"sheet_name": "Nope"}).status_code == 422
    r = client.post(f"/api/v1/datasets/{ds_id}/select-sheet", headers=user["headers"], json={"sheet_name": "Summary"})
    assert r.status_code == 200
    ds = client.get(f"/api/v1/datasets/{ds_id}", headers=user["headers"]).json()
    assert ds["processing_status"] == "READY" and ds["selected_sheet"] == "Summary" and ds["row_count"] == 5
    # Switching sheets re-parses.
    client.post(f"/api/v1/datasets/{ds_id}/select-sheet", headers=user["headers"], json={"sheet_name": "Employees"})
    ds = client.get(f"/api/v1/datasets/{ds_id}", headers=user["headers"]).json()
    assert ds["row_count"] == 220


def test_rejects_bad_extension_and_spoofed_content(client, user):
    h = user["headers"]
    assert upload(client, h, "data.txt", b"a,b\n1,2\n").status_code == 422
    assert upload(client, h, "data.exe", b"MZ\x90\x00").status_code == 422
    r = upload(client, h, "fake.xlsx", b"a,b\n1,2\n")
    assert r.status_code == 422 and r.json()["error"]["code"] == "invalid_file_content"
    assert upload(client, h, "fake.xls", b"PK\x03\x04garbage").status_code == 422
    assert upload(client, h, "binary.csv", b"PK\x03\x04\x00\x00binary").status_code == 422
    assert upload(client, h, "empty.csv", b"").status_code == 422


def test_header_only_csv_fails_cleanly(client, user):
    r = upload(client, user["headers"], "header.csv", b"a,b,c\n")
    assert r.status_code == 201
    ds = client.get(f"/api/v1/datasets/{r.json()['dataset']['id']}", headers=user["headers"]).json()
    assert ds["processing_status"] == "FAILED" and "no data rows" in ds["error_message"]
    task = client.get(f"/api/v1/tasks/{r.json()['task_id']}/status", headers=user["headers"]).json()
    assert task["status"] == "FAILED" and task["error"]


def test_path_traversal_filename_is_neutralised(client, user):
    content = csv_bytes(pd.DataFrame({"x": [1, 2, 3], "y": ["a", "b", "c"]}))
    r = upload(client, user["headers"], "../../../etc/evil.csv", content)
    assert r.status_code == 201
    ds = r.json()["dataset"]
    assert ds["original_filename"] == "evil.csv"
    # Stored files live inside the per-user upload dir under generated names only.
    stored = list((settings.UPLOAD_DIR / str(user["user"]["id"])).iterdir())
    assert stored and all("evil" not in p.name for p in stored)


def test_size_limit(client, user, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 0)
    r = upload(client, user["headers"], "big.csv", b"a,b\n" + b"1,2\n" * 100)
    assert r.status_code == 413


def test_delete_removes_files(client, user):
    ds = upload_sample(client, user["headers"], "inventory.csv")
    before = set((settings.UPLOAD_DIR / str(user["user"]["id"])).iterdir())
    assert client.delete(f"/api/v1/datasets/{ds['id']}", headers=user["headers"]).status_code == 204
    after = set((settings.UPLOAD_DIR / str(user["user"]["id"])).iterdir())
    assert len(after) <= len(before) - 2  # original + parsed copy removed
    assert client.get(f"/api/v1/datasets/{ds['id']}", headers=user["headers"]).status_code == 404


def test_xlsx_with_mixed_types(client, user):
    df = pd.DataFrame({"mixed": [1, "two", 3.5, None, "five"], "amount": [10, 20, 30, 40, 50]})
    buf = io.BytesIO()
    df.to_excel(buf, index=False)
    r = upload(client, user["headers"], "mixed.xlsx", buf.getvalue())
    assert r.status_code == 201
    ds = client.get(f"/api/v1/datasets/{r.json()['dataset']['id']}", headers=user["headers"]).json()
    assert ds["processing_status"] == "READY"
