import json
import sys
import time

import pytest
from fastapi.testclient import TestClient

from trainingsplan.config import get_settings
from trainingsplan.web import sync_api
from trainingsplan.web.app import app

JSON = {"Content-Type": "application/json"}


def _fake(script: str):
    return lambda: [sys.executable, "-c", script]


@pytest.fixture
def client(monkeypatch):
    job = sync_api.SyncJob()
    monkeypatch.setattr(sync_api, "job", job)
    with TestClient(app) as c:
        yield c, job, monkeypatch


def _wait(c):
    for _ in range(100):
        s = c.get("/api/sync").json()
        if not s["running"]:
            return s
        time.sleep(0.05)
    raise AssertionError("Sync endet nicht")


def test_sync_runs_and_reports_summary(client):
    c, job, mp = client
    mp.setattr(
        job, "command", _fake("print('3 Aktivitäten gefunden'); print('Fertig: 2 importiert')")
    )
    r = c.post("/api/sync", headers=JSON, json={})
    assert r.status_code == 202
    s = _wait(c)
    assert s["ok"] is True
    assert s["summary"] == "2 importiert"
    assert "3 Aktivitäten gefunden" in s["log"]


def test_second_start_is_rejected_while_running(client):
    c, job, mp = client
    mp.setattr(job, "command", _fake("import time; time.sleep(0.5); print('Fertig: ok')"))
    assert c.post("/api/sync", headers=JSON, json={}).status_code == 202
    assert c.post("/api/sync", headers=JSON, json={}).status_code == 409
    _wait(c)


def test_failure_is_reported(client):
    c, job, mp = client
    mp.setattr(
        job, "command", _fake("import sys; print('Fehler: kein API-Schlüssel'); sys.exit(1)")
    )
    c.post("/api/sync", headers=JSON, json={})
    s = _wait(c)
    assert s["ok"] is False and "Fehler: kein API-Schlüssel" in s["log"]


def test_form_post_is_refused(client):
    c, _, _ = client
    r = c.post("/api/sync", data={"x": "1"})
    assert r.status_code == 415


def test_last_sync_is_read_from_file(client):
    c, _, _ = client
    path = get_settings().data_dir / "last-sync.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"at": "2026-12-30T10:00:00+00:00", "ok": True, "summary": "1 importiert"})
    )
    assert c.get("/api/sync").json()["last"]["summary"] == "1 importiert"


def test_start_page_has_sync_button(client):
    c, _, _ = client
    assert 'id="sync-btn"' in c.get("/").text


def test_write_last_sync():
    from trainingsplan.cli import _write_last_sync

    settings = get_settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    _write_last_sync(settings, "5 importiert", errors=["123: 504"])
    data = json.loads((settings.data_dir / "last-sync.json").read_text())
    assert data["summary"] == "5 importiert" and data["ok"] is False
