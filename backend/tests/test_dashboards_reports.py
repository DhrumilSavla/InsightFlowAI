import io
import json

from openpyxl import load_workbook

from tests.conftest import upload_sample


def test_dashboard_crud(client, user, other_user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    h = user["headers"]
    r = client.post("/api/v1/dashboards", headers=h, json={"dataset_id": ds["id"], "dashboard_name": "Sales overview"})
    assert r.status_code == 201
    d = r.json()
    cfg = d["dashboard_config"]
    assert cfg["kpis"] and cfg["charts"] and cfg["layout"]

    full = client.get(f"/api/v1/dashboards/{d['id']}", headers=h).json()
    assert full["data"]["kpis"] and full["data"]["charts"] and full["dataset_name"] == "sales"

    cfg["filters"] = [{"column": "Region", "op": "eq", "value": "West"}]
    cfg["charts"] = cfg["charts"][:2]
    r = client.put(f"/api/v1/dashboards/{d['id']}", headers=h, json={"dashboard_name": "West", "dashboard_config": cfg})
    assert r.status_code == 200 and r.json()["dashboard_name"] == "West"
    full = client.get(f"/api/v1/dashboards/{d['id']}", headers=h).json()
    assert full["data"]["row_count"] == 117 and len(full["data"]["charts"]) <= 2

    assert any(x["id"] == d["id"] for x in client.get("/api/v1/dashboards", headers=h).json())
    assert client.get(f"/api/v1/dashboards/{d['id']}", headers=other_user["headers"]).status_code == 404
    assert client.put(f"/api/v1/dashboards/{d['id']}", headers=other_user["headers"], json={"dashboard_name": "x"}).status_code == 404
    assert client.put(f"/api/v1/dashboards/{d['id']}", headers=h, json={"dashboard_config": {"layout": [{"type": "evil"}]}}).status_code == 422
    assert client.delete(f"/api/v1/dashboards/{d['id']}", headers=h).status_code == 204
    assert client.get(f"/api/v1/dashboards/{d['id']}", headers=h).status_code == 404


def _generate(client, user, ds_id, rtype, **extra):
    r = client.post(f"/api/v1/reports/{ds_id}/generate", headers=user["headers"], json={"report_type": rtype, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_pdf_report(client, user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    rep = _generate(client, user, ds["id"], "pdf")
    r = client.get(f"/api/v1/reports/{rep['id']}/download", headers=user["headers"])
    assert r.status_code == 200 and r.content[:4] == b"%PDF" and len(r.content) > 5000
    assert r.headers["content-type"] == "application/pdf"
    assert "sales_report.pdf" in r.headers["content-disposition"]


def test_excel_report_sheets(client, user):
    ds = upload_sample(client, user["headers"], "employees.xlsx")
    rep = _generate(client, user, ds["id"], "xlsx")
    r = client.get(f"/api/v1/reports/{rep['id']}/download", headers=user["headers"])
    wb = load_workbook(io.BytesIO(r.content))
    for sheet in ("Dataset Summary", "KPI Summary", "Statistical Analysis", "Insights", "Anomalies"):
        assert sheet in wb.sheetnames


def test_csv_reports_and_formula_injection(client, user):
    import pandas as pd

    from tests.conftest import csv_bytes, upload

    df = pd.DataFrame({"name": ["=HYPERLINK(\"http://evil\")", "ok", "@SUM(A1)"] * 5, "amount": range(15)})
    r = upload(client, user["headers"], "inj.csv", csv_bytes(df))
    ds_id = r.json()["dataset"]["id"]
    rep = _generate(client, user, ds_id, "cleaned_csv")
    text = client.get(f"/api/v1/reports/{rep['id']}/download", headers=user["headers"]).content.decode("utf-8-sig")
    assert "'=HYPERLINK" in text and "'@SUM" in text
    rep = _generate(client, user, ds_id, "csv")
    text = client.get(f"/api/v1/reports/{rep['id']}/download", headers=user["headers"]).content.decode("utf-8-sig")
    assert text.startswith("section,name,value,detail") and "kpi," in text


def test_report_listing_ownership_and_filters(client, user, other_user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    rep = _generate(client, user, ds["id"], "pdf", filters=[{"column": "Region", "op": "eq", "value": "West"}])
    listed = client.get(f"/api/v1/reports/{ds['id']}", headers=user["headers"]).json()
    assert [x["id"] for x in listed] == [rep["id"]]
    assert client.get(f"/api/v1/reports/{rep['id']}/download", headers=other_user["headers"]).status_code == 404
    assert client.get(f"/api/v1/reports/{rep['id']}/download").status_code == 401
    assert client.post(f"/api/v1/reports/{ds['id']}/generate", headers=user["headers"], json={"report_type": "exe"}).status_code == 422
    assert client.delete(f"/api/v1/reports/file/{rep['id']}", headers=user["headers"]).status_code == 204
    assert client.get(f"/api/v1/reports/{rep['id']}/download", headers=user["headers"]).status_code == 404


def test_report_background_task(client, user):
    ds = upload_sample(client, user["headers"], "marketing.csv")
    r = client.post(f"/api/v1/reports/{ds['id']}/generate", headers=user["headers"],
                    json={"report_type": "xlsx", "background": True}).json()
    task = client.get(f"/api/v1/tasks/{r['task_id']}/status", headers=user["headers"]).json()
    assert task["status"] == "COMPLETED", json.dumps(task)
    assert client.get(f"/api/v1/reports/{task['result']['report_id']}/download", headers=user["headers"]).status_code == 200


def test_task_status_ownership(client, user, other_user):
    ds = upload_sample(client, user["headers"], "sales.csv")
    r = client.post(f"/api/v1/insights/{ds['id']}/generate", headers=user["headers"], json={"background": True}).json()
    assert client.get(f"/api/v1/tasks/{r['task_id']}/status", headers=other_user["headers"]).status_code == 404
    assert client.get(f"/api/v1/tasks/{r['task_id']}/status", headers=user["headers"]).json()["status"] == "COMPLETED"
