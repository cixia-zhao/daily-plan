"""后台结算预设停止与午夜熔断，并登记四小时提醒。"""
from __future__ import annotations

from datetime import datetime

from ..database import connect
from .clock import now_iso, parse_iso_datetime, utc_iso
from .reminders import cancel_reminders
from .timer_guard import deadline_for, four_hour_due


def _running_rows(connection):
    return connection.execute(
        """SELECT id,task_id,started_at,auto_stop_at,segment_kind,timer_check_reason
           FROM task_execution_segments WHERE ended_at IS NULL"""
    )


def settle_due(connection, now: datetime | None = None) -> int:
    now = now or parse_iso_datetime(now_iso())
    assert now is not None
    closed: list[int] = []
    for row in _running_rows(connection).fetchall():
        deadline = deadline_for(row, now)
        if deadline is not None:
            midnight = deadline.reason == "midnight"
            connection.execute(
                """UPDATE task_execution_segments SET ended_at=?,stopped_automatically=1,stop_reason=?,auto_stop_at=?,
                       timer_check_reason=CASE WHEN ? THEN 'midnight' ELSE timer_check_reason END,
                       timer_check_resolved_at=CASE WHEN ? THEN NULL ELSE timer_check_resolved_at END WHERE id=?""",
                (deadline.ended_at, deadline.reason, None if midnight else row["auto_stop_at"], midnight, midnight, row["id"]),
            )
            cancel_reminders(connection, row["id"])
            closed.append(row["task_id"])
        elif (threshold := four_hour_due(row, now)) is not None:
            connection.execute(
                "UPDATE task_execution_segments SET timer_check_reason='four_hours' WHERE id=?", (row["id"],),
            )
            connection.execute(
                "INSERT OR IGNORE INTO execution_reminders(segment_id,due_at,kind) VALUES(?,?,'four_hours')",
                (row["id"], utc_iso(threshold)),
            )
    if closed:
        from .execution_engine import sync_plan_tasks_to_db

        plan_ids = {
            plan_row["plan_id"]
            for task_id in set(closed)
            if (plan_row := connection.execute("SELECT plan_id FROM tasks WHERE id=?", (task_id,)).fetchone())
        }
        for plan_id in plan_ids:
            sync_plan_tasks_to_db(connection, plan_id)
    return len(closed)


def dispatch_auto_stops(database_path, *, now: datetime | None = None) -> int:
    effective_now = now or parse_iso_datetime(now_iso())
    assert effective_now is not None
    # 空闲后台轮询与写请求先只读探测，无到期项时不获取写锁。
    with connect(database_path) as connection:
        if not any(deadline_for(row, effective_now) or four_hour_due(row, effective_now) for row in _running_rows(connection)):
            return 0
    with connect(database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        return settle_due(connection, effective_now)
