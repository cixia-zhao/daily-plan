"""One-way Hub reads and explicitly confirmed Daily Plan imports."""
import os
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request

from app.routers.deps import begin_immediate, db_session
from app.services.clock import today_iso
from app.services.hub_bridge import (
    PREVIEW_SCHEDULE_URL, HubId, HubImport, fetch_schedule, import_items, item_states, plan_context, running_hub_context,
)

router = APIRouter(prefix="/hub")


@router.get("/schedule")
def schedule(request: Request):
    day = today_iso()
    default = PREVIEW_SCHEDULE_URL if getattr(request.app.state, "ui_preview", False) else ""
    items = fetch_schedule(os.getenv("PLAN_HUB_API_URL", default).strip(), day)
    if items is None:
        return {"date": day, "items": [], "unavailable": True}
    if not items:
        return {"date": day, "items": []}
    with db_session(request) as connection:
        context = plan_context(connection, day)
        states = item_states(connection, day, list(dict.fromkeys(item.hub_item_id for item in items)))
    return {"date": day, **context, "items": [item.model_dump(mode="json") | states[item.hub_item_id] for item in items]}


@router.get("/context")
def context(request: Request, hub_item_id: Annotated[HubId, Query()]):
    day = today_iso()
    with db_session(request) as connection:
        return {
            "date": day,
            **plan_context(connection, day),
            **item_states(connection, day, [hub_item_id])[hub_item_id],
            "active": running_hub_context(connection),
        }


@router.post("/import")
def add_to_today(payload: HubImport, request: Request):
    day = today_iso()
    if payload.date.isoformat() != day:
        raise HTTPException(409, "日期已变化，请刷新页面后再引入今天")
    with db_session(request) as connection:
        begin_immediate(connection)
        if day != today_iso():
            raise HTTPException(409, "日期已变化，请刷新页面后再引入今天")
        result = import_items(connection, day, payload)
        return {**result, "hub_remaining": plan_context(connection, day)["remaining"]}
