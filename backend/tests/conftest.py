"""Test fixtures. Uses an isolated temporary SQLite database and storage directories."""

import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pandas as pd
import pytest

_TMP = Path(tempfile.mkdtemp(prefix="insightflow_test_"))
os.environ.update({
    "DATABASE_URL": f"sqlite:///{(_TMP / 'test.db').as_posix()}",
    "UPLOAD_DIR": str(_TMP / "uploads"),
    "REPORT_DIR": str(_TMP / "reports"),
    "LLM_PROVIDER": "none",
    "CELERY_ENABLED": "false",
    "SECRET_KEY": "test-secret-key-for-pytest-only-0123456789",
})
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.ai.llm_provider import set_provider_override  # noqa: E402
from app.core.rate_limit import limiter  # noqa: E402
from app.database.base import Base  # noqa: E402
from app.database.connection import engine  # noqa: E402
from app.main import app  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[1] / "sample_data"


@pytest.fixture(scope="session", autouse=True)
def _database():
    if not (SAMPLES / "sales.csv").exists():
        import runpy

        runpy.run_path(str(SAMPLES / "generate_samples.py"), run_name="__main__")
    Base.metadata.create_all(engine)
    yield
    engine.dispose()
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(autouse=True)
def _reset_state():
    limiter.reset()
    limiter.enabled = False
    set_provider_override(None)
    yield
    set_provider_override(None)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


_counter = {"n": 0}


def register(client, name="Test User", password="password123") -> dict:
    _counter["n"] += 1
    email = f"user{_counter['n']}_{os.getpid()}@example.com"
    r = client.post("/api/v1/auth/register", json={"name": name, "email": email, "password": password})
    assert r.status_code == 201, r.text
    data = r.json()
    return {"email": email, "password": password, "token": data["access_token"], "user": data["user"],
            "headers": {"Authorization": f"Bearer {data['access_token']}"}}


@pytest.fixture
def user(client):
    return register(client)


@pytest.fixture
def other_user(client):
    return register(client, name="Other User")


def upload(client, headers, filename, content: bytes, **form):
    return client.post("/api/v1/datasets/upload", headers=headers, files={"file": (filename, content)}, data=form)


def upload_sample(client, headers, name: str) -> dict:
    r = upload(client, headers, name, (SAMPLES / name).read_bytes())
    assert r.status_code == 201, r.text
    body = r.json()
    if body["requires_sheet_selection"]:
        sheet = body["dataset"]["sheet_names"][0]
        r = client.post(f"/api/v1/datasets/{body['dataset']['id']}/select-sheet", headers=headers, json={"sheet_name": sheet})
        assert r.status_code == 200, r.text
    ds = client.get(f"/api/v1/datasets/{body['dataset']['id']}", headers=headers).json()
    assert ds["processing_status"] == "READY", ds
    return ds


def csv_bytes(df: pd.DataFrame, **kw) -> bytes:
    buf = io.StringIO()
    df.to_csv(buf, index=False, **{k: v for k, v in kw.items() if k != "encoding"})
    return buf.getvalue().encode(kw.get("encoding", "utf-8"))
