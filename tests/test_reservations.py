"""Future reservations hold table inventory without altering walk-in tickets."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from backend import reservations, storage
from backend.app import app

PIN = {"X-Admin-Pin": "123456"}


def future_date():
    return (storage.clock().astimezone(ZoneInfo(storage.TIMEZONE)) + timedelta(days=40)).date().isoformat()


def payload(day, party=2, store=1, request_id=None):
    return {"name": "计划聚餐", "party_size": party, "phone": "",
            "store_id": store, "slot_date": day, "slot_time": "17:30",
            "request_id": request_id or str(uuid4())}


def test_month_ahead_confirm_cancel_and_queue_isolation(monkeypatch, tmp_path):
    monkeypatch.setenv("WAITWISE_DB", str(tmp_path / "booking.sqlite3"))
    with TestClient(app) as client:
        day = future_date()
        slots = client.get("/api/reservation-slots", params={"store_id": 1, "date": day, "party_size": 2}).json()
        assert {slot["slot_time"] for slot in slots} == {"11:30", "13:00", "17:30", "19:00", "20:30"}
        assert next(slot for slot in slots if slot["slot_time"] == "17:30")["remaining"] == 3
        key = str(uuid4())
        first = client.post("/api/reservations", json=payload(day, request_id=key))
        again = client.post("/api/reservations", json=payload(day, request_id=key))
        assert first.status_code == 201 and first.json()["id"] == again.json()["id"]
        item = first.json()
        assert item["status"] == "PENDING" and item["store_name"] == "拾味餐厅"
        assert client.get("/api/admin/reservations", params={"store_id": 1}).status_code == 401
        listed = client.get("/api/admin/reservations", params={"store_id": 1}, headers=PIN).json()
        assert [r["id"] for r in listed] == [item["id"]]
        assert client.get("/api/admin/reservations", params={"store_id": 2}, headers=PIN).json() == []
        assert client.post(f"/api/admin/reservations/{item['id']}/confirm", headers=PIN).json()["status"] == "CONFIRMED"
        assert client.get(f"/api/reservations/{item['id']}").json()["confirmed_at"]
        assert client.post(f"/api/reservations/{item['id']}/cancel").json()["status"] == "CANCELLED"
        assert client.post(f"/api/reservations/{item['id']}/cancel").status_code == 409
        assert next(slot for slot in client.get("/api/reservation-slots", params={"store_id": 1, "date": day}).json()
                    if slot["slot_time"] == "17:30")["remaining"] == 3
        assert len(client.get("/api/dashboard?store_id=1", headers=PIN).json()["tickets"]) == 6


def test_slot_capacity_table_fit_and_rejection(monkeypatch, tmp_path):
    monkeypatch.setenv("WAITWISE_DB", str(tmp_path / "capacity.sqlite3"))
    with TestClient(app) as client:
        day = future_date()
        one = client.post("/api/reservations", json=payload(day, party=6, store=2)).json()
        assert one["status"] == "PENDING"
        # One six-seat table exists in this demo store, even though the slot limit is three.
        assert client.post("/api/reservations", json=payload(day, party=6, store=2)).status_code == 409
        assert client.post("/api/admin/reservations/%s/reject" % one["id"], headers=PIN).json()["status"] == "REJECTED"
        assert client.post("/api/reservations", json=payload(day, party=6, store=2)).status_code == 201
        update = {"store_id": 1, "slot_date": day, "slot_time": "17:30", "capacity": 1}
        assert client.put("/api/admin/reservation-slots", json=update).status_code == 401
        assert client.put("/api/admin/reservation-slots", json=update, headers=PIN).status_code == 200
        assert client.post("/api/reservations", json=payload(day)).status_code == 201
        assert client.post("/api/reservations", json=payload(day)).status_code == 409
        assert client.put("/api/admin/reservation-slots", json={**update, "capacity": 0}, headers=PIN).status_code == 409
        assert client.put("/api/admin/reservation-slots", json={**update, "capacity": 6}, headers=PIN).status_code == 400
        assert client.post("/api/admin/reset-demo", headers=PIN).json()["ok"]
        assert client.get("/api/admin/reservations", params={"store_id": 1}, headers=PIN).json() == []
        current = client.get("/api/reservation-slots", params={"store_id": 1, "date": day}).json()
        assert next(slot for slot in current if slot["slot_time"] == "17:30")["capacity"] == 1


def test_concurrent_requests_cannot_overbook(monkeypatch, tmp_path):
    monkeypatch.setenv("WAITWISE_DB", str(tmp_path / "concurrent.sqlite3"))
    with TestClient(app):
        day = future_date()
        def attempt(index):
            try:
                reservations.create(f"顾客{index}", 2, "", 1, day, "19:00", str(uuid4()))
                return True
            except Exception as exc:
                assert getattr(exc, "status_code", None) == 409
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            result = list(pool.map(attempt, range(8)))
        assert sum(result) == 3
        assert len(reservations.list_for_staff(1, day)) == 3


def test_walk_in_call_respects_upcoming_booking(monkeypatch, tmp_path):
    monkeypatch.setenv("WAITWISE_DB", str(tmp_path / "protected.sqlite3"))
    with TestClient(app) as client:
        day = future_date()
        assert client.post("/api/reservations", json=payload(day)).status_code == 201
        target = datetime.combine(datetime.fromisoformat(day).date(), time(16, 45),
                                  tzinfo=ZoneInfo(storage.TIMEZONE)).astimezone(timezone.utc)
        offset = round((target - storage.now_utc()).total_seconds() / 60)
        with storage.transaction() as con:
            con.execute("UPDATE settings SET value=? WHERE key='offset_minutes'", (str(offset),))
        blocked = client.post("/api/admin/call-next", json={"table_id": 1}, headers=PIN)
        assert blocked.status_code == 409
        assert "预约" in blocked.json()["detail"]
        assert client.post("/api/admin/call-next", json={"table_id": 2}, headers=PIN).status_code == 200
