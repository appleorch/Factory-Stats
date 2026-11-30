import importlib
import os

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PLANTMAP_DATA", str(tmp_path))
    monkeypatch.setenv("PLANTMAP_ADMIN_PIN", "1111")
    monkeypatch.setenv("PLANTMAP_PLANNER_PIN", "2222")
    monkeypatch.setenv("PLANTMAP_INGEST_KEY", "k")
    from server import app as app_mod, db
    db.reset_for_tests(tmp_path)
    importlib.reload(app_mod)
    app_mod._last_hist.clear()
    with TestClient(app_mod.app) as c:
        yield c


ADMIN = {"X-Pin": "1111"}
KEY = {"X-Ingest-Key": "k"}
BOX = [[0, 0], [10, 0], [10, 10], [0, 10]]


def test_ingest_requires_key(client):
    assert client.post("/api/ingest", json={"source": "t", "readings": []}).status_code == 401
    assert client.post("/api/ingest", json={"source": "t", "readings": []}, headers={"X-Ingest-Key": "wrong"}).status_code == 401


def test_editing_requires_pin(client):
    body = {"name": "Press 1", "kind": "machine", "polygon": BOX}
    assert client.put("/api/assets/IMM-01", json=body).status_code == 403
    assert client.put("/api/assets/IMM-01", json=body, headers={"X-Pin": "2222"}).status_code == 403  # planner
    assert client.put("/api/assets/IMM-01", json=body, headers=ADMIN).status_code == 200


def test_ingest_rejects_bad_data(client):
    bad = [
        {"source": "t", "readings": [{"asset": "IMM-01", "metric": "Bad Metric!", "value": 1}]},
        {"source": "t", "readings": [{"asset": "x" * 100, "metric": "status", "value": 1}]},
        {"source": "t", "readings": [{"asset": "IMM-01", "metric": "note", "value": "y" * 500}]},
        {"source": "t", "inventory": [{"part": "P", "location": "R", "qty": -5}]},
    ]
    for b in bad:
        assert client.post("/api/ingest", json=b, headers=KEY).status_code == 422


def test_ingest_status_flow(client):
    client.put("/api/assets/IMM-01", json={"name": "Press 1", "kind": "machine", "polygon": BOX}, headers=ADMIN)
    r = client.post("/api/ingest", headers=KEY, json={"source": "t", "readings": [
        {"asset": "IMM-01", "metric": "status", "value": "Fault"},
        {"asset": "IMM-01", "metric": "down_reason", "value": "Mold jam"},
        {"asset": "IMM-01", "metric": "cycle_time_s", "value": 31.5},
        {"asset": "IMM-01", "metric": "status", "value": "2099-01-01T00:00:00Z"},  # odd but valid text
    ]})
    assert r.status_code == 200
    live = client.get("/api/live").json()
    assert live["latest"]["IMM-01"]["cycle_time_s"]["v"] == 31.5
    r = client.post("/api/ingest", headers=KEY, json={"source": "t", "readings": [
        {"asset": "IMM-01", "metric": "status", "value": "x", "ts": "2999-01-01T00:00:00Z"}]})
    assert r.json()["rejected"] == 1  # future timestamps are refused


def test_down_reason_recorded(client):
    client.post("/api/ingest", headers=KEY, json={"source": "t", "readings": [
        {"asset": "M", "metric": "status", "value": "fault"},
        {"asset": "M", "metric": "down_reason", "value": "Robot fault"}]})
    client.put("/api/assets/M", json={"name": "M", "kind": "machine", "polygon": BOX}, headers=ADMIN)
    d = client.get("/api/assets/M/detail").json()
    assert d["latest"]["status"]["v"] == "down"
    assert d["breakdown"]["recent_downs"][0]["reason"] == "Robot fault"


def test_inventory_snapshot_replaces_location(client):
    client.post("/api/ingest", headers=KEY, json={"source": "t", "inventory": [
        {"part": "A", "location": "R1", "qty": 10}, {"part": "B", "location": "R1", "qty": 5}]})
    client.post("/api/ingest", headers=KEY, json={"source": "t", "inventory": [{"part": "A", "location": "R1", "qty": 7}]})
    inv = client.get("/api/inventory").json()["parts"]
    assert [(i["part"], i["qty"]) for i in inv] == [("A", 7)]


def test_orders_and_plan(client):
    client.put("/api/assets/M1", json={"name": "Press 1", "kind": "machine", "polygon": BOX}, headers=ADMIN)
    client.put("/api/parts/P1", headers=ADMIN, json={"cycle_time_s": 30, "cavities": 1, "machines": ["M1"]})
    assert client.post("/api/orders", json={"part": "P1", "qty": 1e6, "due": "2020-01-01"}).status_code == 403
    assert client.post("/api/orders", json={"part": "P1", "qty": 1e6, "due": "2020-01-01"}, headers={"X-Pin": "2222"}).status_code == 200
    plan = client.get("/api/plan").json()
    assert plan["orders"][0]["state"] == "late"


def test_dxf_upload(client, tmp_path):
    import ezdxf
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(0, 0), (100, 0), (100, 50), (0, 50)], close=True, dxfattribs={"layer": "WALLS"})
    doc.modelspace().add_line((0, 0), (100, 50), dxfattribs={"layer": "DIMS"})
    p = tmp_path / "plan.dxf"
    doc.saveas(p)
    with p.open("rb") as f:
        r = client.post("/api/layout/upload", files={"file": ("plan.dxf", f, "application/dxf")}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert {l["name"] for l in r.json()["layers"]} == {"WALLS", "DIMS"}
    assert abs(r.json()["width"] / r.json()["height"] - 2) < 0.05
    r = client.post("/api/layout/layers", json={"hidden_layers": ["DIMS"]}, headers=ADMIN)
    assert r.status_code == 200
