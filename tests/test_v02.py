"""V0.2 migration, real aggregation, scheduling policies and event delivery."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from backend import analytics, service, simulation, storage
from backend.app import app

PIN = {"X-Admin-Pin":"123456"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("WAITWISE_DB",str(tmp_path/"v02.sqlite3"))
    with TestClient(app) as c:
        yield c


def create(client, name="顾客"):
    return client.post("/api/tickets",json={"name":name,"party_size":2,
        "arrival_at":storage.iso(storage.clock()+timedelta(minutes=1))}).json()


def test_existing_v01_database_is_migrated_without_losing_ticket(monkeypatch,tmp_path):
    monkeypatch.setenv("WAITWISE_DB",str(tmp_path/"old.sqlite3"))
    with storage.connect() as con:
        con.executescript(storage.SCHEMA.split("CREATE TABLE IF NOT EXISTS merchant_rules")[0])
        con.execute("INSERT INTO settings(key,value) VALUES('offset_minutes','0')")
        con.execute("""INSERT INTO tickets(request_id,number,name,party_size,arrival_at,created_at,updated_at)
          VALUES('old','A001','旧顾客',2,'2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00')""")
    storage.init_db()
    storage.init_db()
    assert storage.one("SELECT name,queue_joined_at FROM tickets WHERE request_id='old'")["name"]=="旧顾客"
    assert storage.one("SELECT COUNT(*) AS count FROM tickets")["count"]==1
    assert service.get_rules()["grace_minutes"]==30


def test_analytics_uses_database_records_and_requires_pin(client):
    assert client.get("/api/admin/analytics").status_code==401
    before=client.get("/api/admin/analytics",headers=PIN).json()
    ticket=create(client)
    client.post(f"/api/tickets/{ticket['id']}/cancel")
    after=client.get("/api/admin/analytics",headers=PIN).json()
    assert after["issued"]==before["issued"]+1
    assert after["cancelled"]==before["cancelled"]+1
    assert sum(h["issued"] for h in after["hourly"])==after["issued"]
    assert after["cancellation_rate"]==round(after["cancelled"]/after["issued"],4)
    assert after["table_count"]==5
    chosen=client.post("/api/admin/call-next",json={"table_id":1},headers=PIN).json()["ticket"]
    client.post(f"/api/admin/seat/{chosen['id']}",headers=PIN)
    client.post("/api/admin/time-travel",json={"minutes":10},headers=PIN)
    occupied=client.get("/api/admin/analytics",headers=PIN).json()
    assert occupied["busy_table_minutes"]>=9.9
    assert occupied["table_utilization"]>0


def test_rules_persist_and_reminder_toggle(client):
    policy={"grace_minutes":45,"confirmation_minutes":15,"recovery_strategy":"requeue","reminders_enabled":False}
    assert client.put("/api/admin/rules",json=policy).status_code==401
    assert client.put("/api/admin/rules",json={**policy,"grace_minutes":121},headers=PIN).status_code==422
    assert client.put("/api/admin/rules",json=policy,headers=PIN).status_code==200
    assert client.get("/api/admin/rules",headers=PIN).json()["confirmation_minutes"]==15
    ticket=create(client)
    client.post("/api/admin/time-travel",json={"minutes":2},headers=PIN)
    assert client.get(f"/api/tickets/{ticket['id']}").json()["phone_requested_at"] is None
    policy["reminders_enabled"]=True
    client.put("/api/admin/rules",json=policy,headers=PIN)
    client.post("/api/admin/tick",headers=PIN)
    assert client.get(f"/api/tickets/{ticket['id']}").json()["phone_requested_at"] is not None
    reply=client.post(f"/api/tickets/{ticket['id']}/phone-reply",json={"response":"on_way"}).json()
    assert abs((storage.as_dt(reply["promise_deadline"])-storage.clock()).total_seconds()/60-15)<1


def test_requeue_and_defer_three_tables(client):
    with storage.transaction() as con:
        for table in ("notifications","events","tickets","counters"):
            con.execute("DELETE FROM "+table)
    policy={"grace_minutes":30,"confirmation_minutes":10,"recovery_strategy":"requeue","reminders_enabled":True}
    client.put("/api/admin/rules",json=policy,headers=PIN)
    first=create(client,"恢复顾客")
    with storage.transaction() as con:
        con.execute("UPDATE tickets SET status='DEFERRED' WHERE id=?",(first["id"],))
    second=create(client,"后来顾客")
    client.post(f"/api/tickets/{second['id']}/arrive")
    recovered=client.post(f"/api/tickets/{first['id']}/arrive").json()
    assert recovered["priority"]==0
    assert recovered["queue_joined_at"]>second["created_at"]
    chosen=client.post("/api/admin/call-next",json={"table_id":1},headers=PIN).json()["ticket"]
    assert chosen["id"]==second["id"]

    client.post("/api/admin/reset-demo",headers=PIN)
    with storage.transaction() as con:
        for table in ("notifications","events","tickets","counters"):
            con.execute("DELETE FROM "+table)
    policy["recovery_strategy"]="defer3"
    client.put("/api/admin/rules",json=policy,headers=PIN)
    first=create(client,"顺延顾客")
    with storage.transaction() as con:
        con.execute("UPDATE tickets SET status='DEFERRED' WHERE id=?",(first["id"],))
    restored=client.post(f"/api/tickets/{first['id']}/arrive").json()
    assert restored["recovery_after_call"]==3
    assert client.get(f"/api/tickets/{first['id']}").json()["calls_remaining"]==3
    others=[]
    for i in range(3):
        item=create(client,f"其他顾客{i}")
        client.post(f"/api/tickets/{item['id']}/arrive")
        others.append(item["id"])
    for table_id in (1,2,3):
        got=client.post("/api/admin/call-next",json={"table_id":table_id},headers=PIN).json()["ticket"]
        assert got["id"] in others
    got=client.post("/api/admin/call-next",json={"table_id":4},headers=PIN).json()["ticket"]
    assert got["id"]==first["id"]


def test_simulation_reproducible_and_auth(client):
    assert client.post("/api/admin/simulations",json={}).status_code==401
    params={"seed":73,"guests":80,"horizon_minutes":300}
    one=client.post("/api/admin/simulations",json=params,headers=PIN).json()
    two=client.post("/api/admin/simulations",json=params,headers=PIN).json()
    assert one==two
    assert one["synthetic"] is True
    assert one["scenario"]!=simulation.run(seed=74,guests=80,horizon=300)["scenario"]
    assert 0<=one["metrics"]["fifo"]["table_utilization"]<=1


def test_websocket_event_cursor_and_admin_auth(client):
    with client.websocket_connect("/ws/updates") as ws:
        ws.send_json({"scope":"public","last_id":0})
        ready=ws.receive_json()
        assert ready["type"]=="ready"
        create(client)
        event=ws.receive_json()
        assert event["type"]=="changed" and event["last_id"]>ready["last_id"]
    create(client)
    with client.websocket_connect("/ws/updates") as ws:
        ws.send_json({"scope":"public","last_id":event["last_id"]})
        assert ws.receive_json()["type"]=="ready"
        replay=ws.receive_json()
        assert replay["type"]=="changed" and replay["last_id"]>event["last_id"]
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/updates") as ws:
            ws.send_json({"scope":"staff","pin":"bad"})
            ws.receive_json()
