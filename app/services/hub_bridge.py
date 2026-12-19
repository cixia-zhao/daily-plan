"""Read Hub's schedule and import explicitly confirmed items into today's plan."""
from __future__ import annotations

import time
from datetime import date
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException
from pydantic import UUID4, BaseModel, ConfigDict, Field, ValidationError

from app.schemas import Category
from app.services.catalog import HUB_INDEPENDENT_CATEGORY, MAX_DAILY_TASKS
from app.services.clock import now_iso
from app.services.execution_engine import (
    build_execution_payload,
    close_active_execution_segment,
    get_active_execution_segment,
    get_plan_row,
    insert_tasks,
    new_focus_group_id,
    prepare_execution_task,
    resolve_paused_focus,
    serialize_execution_segment_row,
    start_effective_segment,
)
from app.services.settings_store import configure_main_projects, get_settings

PREVIEW_SCHEDULE_URL = "http://127.0.0.1:18766/api/daily-schedule"
HTTP_TIMEOUT = 0.6
MAX_SCHEDULE_BYTES = 256 * 1024
HubId = Annotated[int, Field(gt=0, le=9_007_199_254_740_991)]


class HubItem(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    hub_item_id: HubId
    hub_block_id: HubId
    title: str = Field(min_length=1, max_length=200)
    goal: str | None = Field(default=None, max_length=500)
    bucket: Literal["A", "B", "C"]
    scheduled_date: date
    slot: int = Field(ge=1, le=5)


class ScheduledItem(HubItem):
    slot_label: str = Field(min_length=1, max_length=24)
    done: bool


class HubSchedule(BaseModel):
    date: date
    items: list[ScheduledItem]


class HubSelection(HubItem):
    category: Category | None = None


class HubImport(BaseModel):
    request_id: UUID4
    date: date
    mode: Literal["add", "start"]
    expected_status: str | None = None
    items: list[HubSelection] = Field(min_length=1, max_length=MAX_DAILY_TASKS)


def execution_link_item(query, today: str) -> dict | None:
    try:
        item = HubItem.model_validate(dict(query))
    except ValidationError:
        return None
    return item.model_dump(mode="json") if item.scheduled_date.isoformat() >= today else None


def fetch_schedule(endpoint: str, day: str) -> list[ScheduledItem] | None:
    if not endpoint:
        return []
    try:
        url = urlsplit(endpoint)
        if url.scheme not in ("http", "https") or not url.hostname or url.username is not None or url.fragment or url.query:
            return None
        deadline = time.monotonic() + HTTP_TIMEOUT
        content = bytearray()
        with httpx.Client(timeout=HTTP_TIMEOUT, trust_env=False, follow_redirects=False) as client:
            with client.stream("GET", endpoint, params={"date": day}, headers={"Accept": "application/json"}) as response:
                response.raise_for_status()
                for chunk in response.iter_bytes():
                    if time.monotonic() >= deadline or len(content) + len(chunk) > MAX_SCHEDULE_BYTES:
                        return None
                    content.extend(chunk)
        schedule = HubSchedule.model_validate_json(content)
        if schedule.date.isoformat() == day and all(item.scheduled_date == schedule.date for item in schedule.items):
            return schedule.items
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, RecursionError):
        pass
    return None


def imported_tasks(connection, day: str) -> dict[int, dict]:
    rows = connection.execute(
        """SELECT t.id, t.hub_item_id, t.category, t.completion_criteria, (
               COALESCE(t.actual_minutes, 0) > 0 OR EXISTS (
                   SELECT 1 FROM task_execution_segments WHERE task_id=t.id
               ) OR EXISTS (
                   SELECT 1 FROM task_duration_records WHERE task_id=t.id
               )
           ) AS category_locked FROM tasks t JOIN plans p ON p.id=t.plan_id
           WHERE p.plan_date=? AND t.hub_item_id IS NOT NULL""", (day,),
    )
    return {row["hub_item_id"]: dict(row) for row in rows}


def item_states(connection, day: str, ids: list[int]) -> dict:
    existing = imported_tasks(connection, day)
    placeholders = ",".join("?" for _ in ids)
    preferences = dict(connection.execute(
        f"SELECT hub_item_id, category FROM hub_subject_preferences WHERE hub_item_id IN ({placeholders})", ids,
    ))
    main_categories = get_settings(connection)["main_project_categories"]
    states = {}
    for item_id in ids:
        task = existing.get(item_id)
        category = task["category"] if task else preferences.get(item_id)
        locked = bool(task and task["category_locked"])
        states[item_id] = {
            "task_id": task["id"] if task else None,
            "category": category if category != HUB_INDEPENDENT_CATEGORY and (locked or category in main_categories) else None,
            "category_locked": locked,
            "current_goal": task["completion_criteria"] if task else None,
        }
    return states


def running_hub_context(connection) -> dict | None:
    active = get_active_execution_segment(connection)
    if active and serialize_execution_segment_row(active)["ended_at"] is None:
        return {key: active[key] for key in ("task_id", "task_title", "segment_kind")}
    return None


def plan_context(connection, day: str) -> dict:
    plan = get_plan_row(connection, day)
    if plan:
        count = connection.execute("SELECT COUNT(*) FROM tasks WHERE plan_id=?", (plan["id"],)).fetchone()[0]
    else:
        count = len(configure_main_projects([], get_settings(connection)))
    return {"plan_status": plan["status"] if plan else "new", "remaining": max(0, MAX_DAILY_TASKS - count)}


def _ensure_plan(connection, day: str, settings: dict):
    plan = get_plan_row(connection, day)
    if plan:
        return plan
    main_tasks = configure_main_projects([], settings)
    inserted = connection.execute(
        """INSERT INTO plans(plan_date,energy,available_minutes,day_type,status)
           VALUES(?,'normal',240,'normal','approved')""", (day,),
    )
    insert_tasks(connection, int(inserted.lastrowid), main_tasks)
    return get_plan_row(connection, day)


def import_items(connection, day: str, payload: HubImport) -> dict:
    """Run with the caller's immediate transaction, including any requested timer switch."""
    items = {}
    for item in payload.items:
        items.setdefault(item.hub_item_id, item)
    if payload.mode == "start" and len(payload.items) != 1:
        raise HTTPException(422, "一次只能开始一个事务")
    if any(item.scheduled_date.isoformat() < day for item in items.values()):
        raise HTTPException(422, "只可引入今天或未来的安排")

    request_id = str(payload.request_id)
    signature = payload.model_dump_json(exclude={"request_id"} | ({"expected_status"} if payload.expected_status is None else set()))
    previous = connection.execute("SELECT request_json FROM hub_import_requests WHERE request_id=?", (request_id,)).fetchone()
    if previous:
        if previous["request_json"] != signature:
            raise HTTPException(409, "这次确认已用于其他操作，请重新打开确认卡")
        if not items.keys() <= imported_tasks(connection, day).keys():
            raise HTTPException(409, "这次引入的记录已清空，请重新打开确认卡")
        return build_execution_payload(connection, day)

    settings = get_settings(connection)
    if payload.expected_status and plan_context(connection, day)["plan_status"] != payload.expected_status:
        raise HTTPException(409, "今日清单已变化，请刷新后重新确认")
    plan = _ensure_plan(connection, day, settings)
    existing = imported_tasks(connection, day)
    count, position = connection.execute(
        "SELECT COUNT(*), COALESCE(MAX(position), -1) FROM tasks WHERE plan_id=?", (plan["id"],),
    ).fetchone()
    if count + sum(item_id not in existing for item_id in items) > MAX_DAILY_TASKS:
        raise HTTPException(422, f"当天最多 {MAX_DAILY_TASKS} 项活动，还可加入 {max(0, MAX_DAILY_TASKS - count)} 项")

    task_ids = []
    changed = False
    for item_id, item in items.items():
        task = existing.get(item_id)
        category = item.category or HUB_INDEPENDENT_CATEGORY
        if item.category and item.category not in settings["main_project_categories"] and (not task or task["category"] != category):
            raise HTTPException(422, "科目已从主航线移除，请重新选择")
        if task and task["category_locked"] and task["category"] != category:
            raise HTTPException(409, "这项事务已有今日记录，已保留原科目")

        fields = (item.title, category, item.goal or "", item.hub_block_id,
                  item.scheduled_date.isoformat(), item.slot, item.bucket)
        if task:
            task_id = task["id"]
            updated = connection.execute(
                """UPDATE tasks SET title=?, category=?, completion_criteria=?, hub_block_id=?,
                   hub_scheduled_date=?, hub_slot=?, hub_bucket=?
                   WHERE id=? AND (title,category,completion_criteria,hub_block_id,hub_scheduled_date,hub_slot,hub_bucket)
                       IS NOT (?, ?, ?, ?, ?, ?, ?)""", (*fields, task_id, *fields),
            )
            changed = changed or bool(updated.rowcount)
        else:
            position += 1
            inserted = connection.execute(
                """INSERT INTO tasks(title,category,completion_criteria,hub_block_id,hub_scheduled_date,hub_slot,hub_bucket,
                   plan_id,hub_item_id,position,estimated_minutes,priority,task_type,source)
                   VALUES(?,?,?,?,?,?,?,?,?,?,0,3,'todo','hub')""", (*fields, plan["id"], item_id, position),
            )
            task_id = int(inserted.lastrowid)
            changed = True
        connection.execute(
            """INSERT INTO hub_subject_preferences(hub_item_id,category) VALUES(?,?)
               ON CONFLICT(hub_item_id) DO UPDATE SET category=excluded.category
               WHERE category IS NOT excluded.category""", (item_id, category),
        )
        task_ids.append(task_id)

    if plan["status"] == "draft" or plan["status"] == "submitted" and changed:
        connection.execute("UPDATE plans SET status='approved' WHERE id=?", (plan["id"],))
    if payload.mode == "start":
        task_id, = task_ids
        active = get_active_execution_segment(connection)
        if not active or active["task_id"] != task_id or active["segment_kind"] != "effective":
            task = connection.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            prepare_execution_task(connection, task)
            close_active_execution_segment(connection, stop_reason="switched")
            started_at = now_iso()
            resolve_paused_focus(connection, day, started_at)
            start_effective_segment(connection, day, task, None, None, started_at, new_focus_group_id(), True)
    connection.execute(
        "INSERT INTO hub_import_requests(request_id,request_json) VALUES(?,?)",
        (request_id, signature),
    )
    return build_execution_payload(connection, day)
