"""Dashboard tests (B7.10): the FastAPI app and its API endpoints."""

from __future__ import annotations

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from repro_agent.config import Settings  # noqa: E402
from repro_agent.monitor.dashboard import create_app  # noqa: E402


def test_dashboard_endpoints(tmp_path):
    settings = Settings.isolated(tmp_path)
    app = create_app(settings)
    client = TestClient(app)

    # Static page.
    r = client.get("/")
    assert r.status_code == 200
    assert "Repro Agent" in r.text
    assert "KILL" in r.text

    # State (empty initially).
    r = client.get("/api/state")
    assert r.status_code == 200
    data = r.json()
    assert data["incidents"] == []
    assert data["budget"]["killed"] is False
    assert data["sandbox"]["network"] == "none"

    # Kill button triggers the kill switch.
    r = client.post("/api/kill", params={"reason": "test"})
    assert r.status_code == 200
    assert r.json()["killed"] is True
    # State now reports killed.
    r = client.get("/api/state")
    assert r.json()["budget"]["killed"] is True


def test_dashboard_approve_endpoint(tmp_path):
    settings = Settings.isolated(tmp_path)
    app = create_app(settings)
    client = TestClient(app)

    # Enqueue an approval via the store, then decide it via the API.
    from repro_agent.models import ApprovalRequest
    from repro_agent.store import Store

    store = Store(settings.state_dir() / "incidents.db")
    req = store.request_approval(
        ApprovalRequest(id="ap-1", incident_run_id="r1", tool="push_branch"))
    r = client.post("/api/approve",
                    params={"approval_id": req.id, "approved": "true"})
    assert r.status_code == 200
    assert r.json()["status"] == "approved"
    # No longer pending.
    state = client.get("/api/state").json()
    assert all(a["id"] != "ap-1" for a in state["approvals"])
