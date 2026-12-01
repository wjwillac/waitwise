"""HTTP API and static frontend for the WaitWise Codespaces project."""
from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4

from typing import Literal

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import analytics, reservations, service, simulation, storage

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
ADMIN_PIN = os.getenv("ADMIN_PIN", "123456")


@asynccontextmanager
async def lifespan(app: FastAPI):
    storage.init_db()
    async def clock_worker():
        while True:
            try:
                await asyncio.to_thread(service.tick)
            except Exception as exc:
                print(f"clock worker error: {exc}")
            await asyncio.sleep(8)
    task = asyncio.create_task(clock_worker())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(title="WaitWise · 智能候位系统", version="0.4.0", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=FRONTEND), name="assets")


def require_admin(x_admin_pin: str | None = Header(default=None)):
    if x_admin_pin != ADMIN_PIN:
        raise HTTPException(status_code=401, detail="商家演示 PIN 不正确")


class TicketIn(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    party_size: int = Field(ge=1, le=6)
    arrival_at: str
    phone: str = Field(default="", max_length=30)
    store_id: int = Field(default=1, ge=1)
    request_id: str = Field(default_factory=lambda: str(uuid4()), max_length=100)


class ReservationIn(BaseModel):
    name: str = Field(min_length=1, max_length=24)
    party_size: int = Field(ge=1, le=6)
    phone: str = Field(default="", max_length=30)
    store_id: int = Field(ge=1)
    slot_date: str
    slot_time: str
    request_id: str = Field(default_factory=lambda: str(uuid4()), max_length=100)


class SlotCapacityIn(BaseModel):
    store_id: int = Field(ge=1)
    slot_date: str
    slot_time: str
    capacity: int = Field(ge=0, le=20)


class ArrivalIn(BaseModel):
    arrival_at: str


class PhoneReply(BaseModel):
    response: str


class TableAction(BaseModel):
    table_id: int


class ClockAction(BaseModel):
    minutes: int = Field(ge=-180, le=240)


class MerchantRules(BaseModel):
    grace_minutes: int = Field(ge=0, le=120)
    confirmation_minutes: int = Field(ge=1, le=60)
    recovery_strategy: Literal["priority", "defer3", "requeue"]
    reminders_enabled: bool


class SimulationInput(BaseModel):
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    guests: int = Field(default=60, ge=5, le=300)
    horizon_minutes: int = Field(default=240, ge=60, le=720)


@app.get("/")
def customer():
    return FileResponse(FRONTEND / "index.html")


@app.get("/staff")
def staff():
    return FileResponse(FRONTEND / "index.html")


@app.get("/api/health")
def health():
    return {"ok": True, "version": app.version}


@app.get("/api/stores")
def stores():
    return service.stores()


@app.get("/api/reservation-slots")
def reservation_slots(store_id: int, date: str, party_size: int = 2):
    return reservations.slots(store_id, date, party_size)


@app.post("/api/reservations", status_code=201)
def create_reservation(req: ReservationIn):
    return reservations.create(req.name, req.party_size, req.phone, req.store_id,
                               req.slot_date, req.slot_time, req.request_id)


@app.get("/api/reservations/{reservation_id}")
def reservation(reservation_id: int):
    # Demo-only ID access; production requires authenticated owner sessions.
    return reservations.get(reservation_id)


@app.post("/api/reservations/{reservation_id}/cancel")
def cancel_reservation(reservation_id: int):
    return reservations.change_status(reservation_id, "CANCELLED")


@app.get("/api/admin/reservations")
def staff_reservations(store_id: int, date: str | None = None,
                       x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return reservations.list_for_staff(store_id, date)


@app.post("/api/admin/reservations/{reservation_id}/confirm")
def confirm_reservation(reservation_id: int, x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return reservations.change_status(reservation_id, "CONFIRMED")


@app.post("/api/admin/reservations/{reservation_id}/reject")
def reject_reservation(reservation_id: int, x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return reservations.change_status(reservation_id, "REJECTED")


@app.put("/api/admin/reservation-slots")
def update_reservation_slot(req: SlotCapacityIn, x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return reservations.set_slot_capacity(req.store_id, req.slot_date, req.slot_time, req.capacity)


@app.get("/api/dashboard")
def dashboard(store_id: int = 1, x_admin_pin: str | None = Header(default=None)):
    result = service.dashboard(include_details=x_admin_pin == ADMIN_PIN, store_id=store_id)
    if x_admin_pin != ADMIN_PIN:
        # Public page needs only aggregate counts and available table information.
        result["tables"]=[{"id":x["id"],"capacity":x["capacity"],"status":x["status"]} for x in result["tables"]]
        result["events"]=[]
    return result


@app.post("/api/tickets", status_code=201)
def create_ticket(req: TicketIn):
    return service.new_ticket(req.name,req.party_size,req.arrival_at,req.phone,req.request_id,req.store_id)


@app.get("/api/tickets/{ticket_id}")
def ticket(ticket_id: int):
    # Demo-only access model. Production must use authenticated owner sessions.
    return service.get_ticket(ticket_id)


@app.post("/api/tickets/{ticket_id}/arrive")
def arrive(ticket_id: int):
    return service.arrive(ticket_id)


@app.post("/api/tickets/{ticket_id}/arrival")
def arrival(ticket_id: int, req: ArrivalIn):
    return service.update_arrival(ticket_id, req.arrival_at)


@app.post("/api/tickets/{ticket_id}/phone-reply")
def phone_reply(ticket_id: int, req: PhoneReply):
    return service.phone_respond(ticket_id, req.response)


@app.post("/api/tickets/{ticket_id}/cancel")
def cancel(ticket_id: int):
    return service.cancel(ticket_id)


@app.post("/api/admin/verify")
def verify_admin(x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return {"ok":True}


@app.post("/api/admin/tick")
def tick(x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return {"changed":service.tick()}


@app.post("/api/admin/call-next")
def call_next(req:TableAction,x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return service.call_next(req.table_id)


@app.post("/api/admin/seat/{ticket_id}")
def seat(ticket_id:int,x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return service.seat(ticket_id)


@app.post("/api/admin/skip/{ticket_id}")
def skip(ticket_id:int,x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return service.skip_called(ticket_id)


@app.post("/api/admin/finish")
def finish(req:TableAction,x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return service.finish(req.table_id)


@app.post("/api/admin/time-travel")
def time_travel(req:ClockAction,x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return service.advance(req.minutes)


@app.post("/api/admin/reset-demo")
def reset(x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return service.reset_demo()


@app.get("/api/admin/analytics")
def merchant_analytics(store_id: int = 1, x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return analytics.report(store_id)


@app.get("/api/admin/rules")
def merchant_rules(x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return service.get_rules()


@app.put("/api/admin/rules")
def save_merchant_rules(req: MerchantRules, x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return service.update_rules(req.grace_minutes,req.confirmation_minutes,
                                req.recovery_strategy,req.reminders_enabled)


@app.post("/api/admin/simulations")
def simulate(req: SimulationInput, x_admin_pin: str | None = Header(default=None)):
    require_admin(x_admin_pin)
    return simulation.run(req.seed,req.guests,req.horizon_minutes)


@app.websocket("/ws/updates")
async def updates(ws: WebSocket):
    await ws.accept()
    try:
        hello = await asyncio.wait_for(ws.receive_json(),timeout=5)
        if not isinstance(hello,dict):
            await ws.close(code=1008)
            return
        if hello.get("scope") == "staff" and hello.get("pin") != ADMIN_PIN:
            await ws.close(code=1008)
            return
        if hello.get("scope") not in ("public", "staff"):
            await ws.close(code=1008)
            return
        cursor = max(0,int(hello.get("last_id",0)))
        if cursor == 0:
            row = storage.one("SELECT COALESCE(MAX(id),0) AS id FROM events")
            cursor = row["id"]
        await ws.send_json({"type":"ready","last_id":cursor})
        heartbeat = 0
        while True:
            rows = await asyncio.to_thread(storage.query,
                "SELECT id FROM events WHERE id>? ORDER BY id LIMIT 100",(cursor,))
            if rows:
                cursor = rows[-1]["id"]
                await ws.send_json({"type":"changed","last_id":cursor})
            heartbeat += 1
            if heartbeat % 15 == 0:
                await ws.send_json({"type":"heartbeat","last_id":cursor})
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        pass
    except (asyncio.TimeoutError, ValueError, TypeError):
        await ws.close(code=1008)
