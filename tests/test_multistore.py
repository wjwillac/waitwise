"""Store isolation and unrestricted future booking on a disposable database."""
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from backend import storage
from backend.app import app

PIN = {"X-Admin-Pin": "123456"}


def test_future_booking_store_isolation_and_cancel(monkeypatch, tmp_path):
    monkeypatch.setenv("WAITWISE_DB", str(tmp_path / "stores.sqlite3"))
    with TestClient(app) as client:
        stores = client.get("/api/stores").json()
        assert len(stores) >= 3
        future = storage.iso(storage.clock() + timedelta(days=3, hours=2))
        created = client.post("/api/tickets", json={
            "name": "三天后顾客", "party_size": 2, "store_id": 2,
            "arrival_at": future, "request_id": str(uuid4())
        })
        assert created.status_code == 201, created.text
        ticket_id = created.json()["id"]
        detail = client.get(f"/api/tickets/{ticket_id}").json()
        assert detail["store_name"] == stores[1]["name"]
        assert detail["ahead"] == 0
        assert detail["checked_in_at"] is None

        first = client.get("/api/dashboard?store_id=1", headers=PIN).json()
        second = client.get("/api/dashboard?store_id=2", headers=PIN).json()
        assert len(first["tickets"]) == 6
        assert [t["id"] for t in second["tickets"]] == [ticket_id]
        assert second["stats"]["waiting"] == 1
        assert client.get("/api/admin/analytics?store_id=2", headers=PIN).json()["issued"] == 1
        assert client.get("/api/admin/analytics?store_id=1", headers=PIN).json()["issued"] == 6
        assert client.get("/api/dashboard?store_id=999").status_code == 404

        updated = client.post(f"/api/tickets/{ticket_id}/arrival", json={
            "arrival_at": storage.iso(storage.clock() + timedelta(days=5))
        })
        assert updated.status_code == 200
        assert client.post(f"/api/tickets/{ticket_id}/cancel").json()["status"] == "CANCELLED"
        assert client.get("/api/dashboard?store_id=2", headers=PIN).json()["stats"]["waiting"] == 0


def test_call_and_cancel_stay_inside_store(monkeypatch, tmp_path):
    monkeypatch.setenv("WAITWISE_DB", str(tmp_path / "call.sqlite3"))
    with TestClient(app) as client:
        created = client.post("/api/tickets", json={
            "name": "二店顾客", "party_size": 2, "store_id": 2,
            "arrival_at": storage.iso(storage.clock() + timedelta(minutes=30)),
            "request_id": str(uuid4())
        }).json()
        client.post(f"/api/tickets/{created['id']}/arrive")
        table_id = client.get("/api/dashboard?store_id=2", headers=PIN).json()["tables"][0]["id"]
        called = client.post("/api/admin/call-next", json={"table_id": table_id}, headers=PIN).json()["ticket"]
        assert called["id"] == created["id"]
        assert client.post(f"/api/tickets/{created['id']}/cancel").json()["status"] == "CANCELLED"
        table = client.get("/api/dashboard?store_id=2", headers=PIN).json()["tables"][0]
        assert table["status"] == "FREE" and table["ticket_id"] is None
        assert len(client.get("/api/dashboard?store_id=1", headers=PIN).json()["tickets"]) == 6
