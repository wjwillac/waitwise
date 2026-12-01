"""Merchant analytics computed from committed SQLite ticket and table records."""
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import storage


def report(store_id=1):
    with storage.connect() as con:
        store = con.execute("SELECT name FROM stores WHERE id=?", (store_id,)).fetchone()
        if not store:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="门店不存在")
        now = storage.clock(con)
        local = now.astimezone(ZoneInfo(storage.TIMEZONE))
        start = datetime.combine(local.date(), time.min, ZoneInfo(storage.TIMEZONE))
        end = start + timedelta(days=1)
        start_utc, end_utc = storage.iso(start), storage.iso(end)
        issued = con.execute("SELECT COUNT(*) FROM tickets WHERE store_id=? AND created_at>=? AND created_at<?",
                             (store_id,start_utc,end_utc)).fetchone()[0]
        seated = con.execute("SELECT COUNT(*) FROM tickets WHERE store_id=? AND seated_at>=? AND seated_at<?",
                             (store_id,start_utc,end_utc)).fetchone()[0]
        cancelled = con.execute("""SELECT COUNT(*) FROM tickets WHERE store_id=? AND status='CANCELLED'
          AND created_at>=? AND created_at<?""",(store_id,start_utc,end_utc)).fetchone()[0]
        average_wait = con.execute("""SELECT AVG(MAX(0,
          (julianday(seated_at)-julianday(checked_in_at))*1440)) FROM tickets
          WHERE store_id=? AND seated_at>=? AND seated_at<? AND checked_in_at IS NOT NULL""",
          (store_id,start_utc,end_utc)).fetchone()[0]
        # A completed seating contributes only its overlap with the current local day.
        busy = con.execute("""SELECT COALESCE(SUM(MAX(0,
          (julianday(MIN(COALESCE(finished_at,?),?))-
           julianday(MAX(seated_at,?)))*1440)),0)
          FROM tickets WHERE store_id=? AND seated_at IS NOT NULL AND seated_at<?
          AND (finished_at IS NULL OR finished_at>?)""",
          (storage.iso(now),storage.iso(now),start_utc,store_id,storage.iso(now),start_utc)).fetchone()[0]
        table_count = con.execute("SELECT COUNT(*) FROM tables WHERE store_id=?",(store_id,)).fetchone()[0]
        elapsed = max(0,(now-start.astimezone(timezone.utc)).total_seconds()/60)
        hourly = []
        for hour in range(24):
            lo = start + timedelta(hours=hour)
            hi = min(lo+timedelta(hours=1),end)
            count = con.execute("SELECT COUNT(*) FROM tickets WHERE store_id=? AND created_at>=? AND created_at<?",
                                (store_id,storage.iso(lo),storage.iso(hi))).fetchone()[0]
            hourly.append({"hour":hour,"issued":count})
        return {
            "store_id":store_id,"store_name":store["name"],
            "date":local.date().isoformat(),"time_zone":storage.TIMEZONE,
            "source":"SQLite tickets/tables (includes demo seed records)",
            "issued":issued,"seated":seated,
            "cancelled":cancelled,
            "cancellation_rate":round(cancelled/issued,4) if issued else 0,
            "average_wait_minutes":round(average_wait or 0,1),
            "table_utilization":round(min(1,busy/(table_count*elapsed)),4) if table_count and elapsed else 0,
            "busy_table_minutes":round(busy,1),"elapsed_minutes":round(elapsed,1),
            "table_count":table_count,"hourly":hourly,
        }
