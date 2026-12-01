"""Future table reservations, separate from the walk-in waiting queue."""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from . import storage
from .events import emit

ACTIVE = ("PENDING", "CONFIRMED")


def fail(code, message):
    raise HTTPException(status_code=code, detail=message)


def parse_slot(slot_date, slot_time):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", slot_date) or not re.fullmatch(r"\d{2}:\d{2}", slot_time):
        fail(400, "请选择有效的预约日期和时段")
    try:
        day, at = date.fromisoformat(slot_date), time.fromisoformat(slot_time)
    except ValueError:
        fail(400, "请选择有效的预约日期和时段")
    return datetime.combine(day, at, tzinfo=ZoneInfo(storage.TIMEZONE))


def store_name(con, store_id):
    row = con.execute("SELECT name FROM stores WHERE id=?", (store_id,)).fetchone()
    if not row: fail(404, "门店不存在")
    return row["name"]


def rule_capacity(con, store_id, slot_date, slot_time):
    rule = con.execute("SELECT capacity FROM reservation_slot_rules WHERE store_id=? AND slot_time=?",
                       (store_id, slot_time)).fetchone()
    if not rule: fail(404, "该门店没有提供此预约时段")
    override = con.execute("""SELECT capacity FROM reservation_slot_overrides
      WHERE store_id=? AND slot_date=? AND slot_time=?""",
      (store_id, slot_date, slot_time)).fetchone()
    return override["capacity"] if override else rule["capacity"]


def active_parties(con, store_id, slot_date, slot_time):
    return [r["party_size"] for r in con.execute("""SELECT party_size FROM reservations
      WHERE store_id=? AND slot_date=? AND slot_time=? AND status IN ('PENDING','CONFIRMED')""",
      (store_id, slot_date, slot_time))]


def seats_fit(con, store_id, parties):
    tables = [r["capacity"] for r in con.execute("SELECT capacity FROM tables WHERE store_id=? ORDER BY capacity,id", (store_id,))]
    for party in sorted(parties, reverse=True):
        match = next((i for i, seats in enumerate(tables) if seats >= party), None)
        if match is None:
            return False
        tables.pop(match)
    return True


def protected_tables(con, store_id, now):
    """Hold matching tables for bookings within a 90-minute dining window."""
    rows = con.execute("""SELECT party_size,slot_date,slot_time FROM reservations
      WHERE store_id=? AND status IN ('PENDING','CONFIRMED')""", (store_id,)).fetchall()
    groups = {}
    for row in rows:
        start = parse_slot(row["slot_date"], row["slot_time"])
        if now - timedelta(minutes=90) <= start < now + timedelta(minutes=90):
            groups.setdefault((row["slot_date"], row["slot_time"]), []).append(row["party_size"])
    inventory = [dict(r) for r in con.execute("SELECT id,capacity FROM tables WHERE store_id=? ORDER BY capacity,id", (store_id,))]
    protected = set()
    for parties in groups.values():
        tables = inventory.copy()
        for party in sorted(parties, reverse=True):
            match = next((i for i, table in enumerate(tables) if table["capacity"] >= party), None)
            if match is not None:
                protected.add(tables.pop(match)["id"])
    return protected


def slots(store_id, slot_date, party_size=2):
    parse_slot(slot_date, "00:00")
    if party_size < 1 or party_size > 6: fail(400, "用餐人数需为 1–6 人")
    with storage.connect() as con:
        store_name(con, store_id)
        rules = con.execute("SELECT slot_time FROM reservation_slot_rules WHERE store_id=? ORDER BY slot_time", (store_id,)).fetchall()
        now = storage.clock(con)
        result = []
        for rule in rules:
            slot_time = rule["slot_time"]
            cap = rule_capacity(con, store_id, slot_date, slot_time)
            parties = active_parties(con, store_id, slot_date, slot_time)
            remaining = max(0, cap - len(parties))
            available = bool(remaining and parse_slot(slot_date, slot_time) > now and seats_fit(con, store_id, [*parties, party_size]))
            result.append({"store_id": store_id, "slot_date": slot_date, "slot_time": slot_time,
                           "capacity": cap, "booked": len(parties), "remaining": remaining,
                           "available": available})
        return result


def detail(con, reservation_id):
    row = con.execute("""SELECT r.*,s.name AS store_name FROM reservations r
      JOIN stores s ON s.id=r.store_id WHERE r.id=?""", (reservation_id,)).fetchone()
    if not row: fail(404, "未找到此预约记录")
    return dict(row)


def get(reservation_id):
    with storage.connect() as con:
        return detail(con, reservation_id)


def create(name, party_size, phone, store_id, slot_date, slot_time, request_id):
    when = parse_slot(slot_date, slot_time)
    if not name.strip(): fail(400, "请填写称呼")
    if party_size < 1 or party_size > 6: fail(400, "用餐人数需为 1–6 人")
    with storage.transaction() as con:
        previous = con.execute("SELECT id FROM reservations WHERE request_id=?", (request_id,)).fetchone()
        if previous: return detail(con, previous["id"])
        store = store_name(con, store_id)
        if when <= storage.clock(con): fail(400, "请选择未来的预约时段")
        capacity = rule_capacity(con, store_id, slot_date, slot_time)
        parties = active_parties(con, store_id, slot_date, slot_time)
        if len(parties) >= capacity or not seats_fit(con, store_id, [*parties, party_size]):
            fail(409, "该时段名额已满，请选择其他时段")
        stamp = storage.iso(storage.clock(con))
        cur = con.execute("""INSERT INTO reservations(request_id,store_id,name,party_size,phone,slot_date,slot_time,status,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,'PENDING',?,?)""",
          (request_id, store_id, name.strip(), party_size, phone.strip(), slot_date, slot_time, stamp, stamp))
        emit(con, "ReservationRequested", None, f"{store} {slot_date} {slot_time} 收到新预约", stamp,
             {"store_id": store_id, "reservation_id": cur.lastrowid})
        return detail(con, cur.lastrowid)


def change_status(reservation_id, status):
    allowed = {"CONFIRMED": ("PENDING",), "REJECTED": ("PENDING",), "CANCELLED": ACTIVE}
    if status not in allowed: fail(400, "未知预约操作")
    with storage.transaction() as con:
        item = detail(con, reservation_id)
        if item["status"] not in allowed[status]: fail(409, "当前预约状态无法执行此操作")
        stamp = storage.iso(storage.clock(con))
        field = {"CONFIRMED": "confirmed_at", "REJECTED": "rejected_at", "CANCELLED": "cancelled_at"}[status]
        con.execute(f"UPDATE reservations SET status=?,{field}=?,updated_at=? WHERE id=?",
                    (status, stamp, stamp, reservation_id))
        message = {"CONFIRMED": "已确认", "REJECTED": "已拒绝", "CANCELLED": "已取消"}[status]
        emit(con, "Reservation" + status.title(), None,
             f"{item['store_name']} {item['slot_date']} {item['slot_time']} 预约{message}", stamp,
             {"store_id": item["store_id"], "reservation_id": reservation_id})
        return detail(con, reservation_id)


def list_for_staff(store_id, slot_date=None):
    with storage.connect() as con:
        store_name(con, store_id)
        if slot_date: parse_slot(slot_date, "00:00")
        sql = """SELECT r.*,s.name AS store_name FROM reservations r
          JOIN stores s ON s.id=r.store_id WHERE r.store_id=?"""
        args = [store_id]
        if slot_date:
            sql += " AND r.slot_date=?"
            args.append(slot_date)
        sql += " ORDER BY r.slot_date ASC,r.slot_time ASC,r.id ASC"
        return [dict(row) for row in con.execute(sql, args)]


def set_slot_capacity(store_id, slot_date, slot_time, capacity):
    parse_slot(slot_date, slot_time)
    if capacity < 0 or capacity > 20: fail(400, "时段名额需为 0–20 桌")
    with storage.transaction() as con:
        store_name(con, store_id)
        rule_capacity(con, store_id, slot_date, slot_time)
        tables = con.execute("SELECT COUNT(*) FROM tables WHERE store_id=?", (store_id,)).fetchone()[0]
        booked = len(active_parties(con, store_id, slot_date, slot_time))
        if capacity > tables: fail(400, f"此门店只有 {tables} 张餐桌")
        if capacity < booked: fail(409, "当前预约数已超过新名额，请先处理预约")
        con.execute("""INSERT INTO reservation_slot_overrides(store_id,slot_date,slot_time,capacity)
          VALUES(?,?,?,?) ON CONFLICT(store_id,slot_date,slot_time) DO UPDATE SET capacity=excluded.capacity""",
          (store_id, slot_date, slot_time, capacity))
        emit(con, "ReservationSlotUpdated", None, f"{slot_date} {slot_time} 预约名额调整为 {capacity} 桌",
             storage.iso(storage.clock(con)), {"store_id": store_id})
        return {"store_id": store_id, "slot_date": slot_date, "slot_time": slot_time, "capacity": capacity}
