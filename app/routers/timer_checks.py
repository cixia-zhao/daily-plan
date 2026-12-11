"""Explicit timing review actions and read-only timing check projections."""
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.routers.deps import begin_immediate, db_session
from app.services.auto_stop import settle_due
from app.services.clock import local_iso, now_iso, parse_iso_datetime
from app.services.execution_engine import check_segment_overlap, sync_plan_tasks_to_db
from app.services.reminders import cancel_reminders
from app.services.timer_guard import deadline_for, four_hour_due, midnight_after

router = APIRouter(prefix="/timer-checks")
CHECK_ROWS = """SELECT s.*, t.title AS task_title, t.plan_id FROM task_execution_segments s
                JOIN tasks t ON t.id=s.task_id"""


class CheckResolution(BaseModel):
    action: Literal["confirm", "correct", "delete"]
    reason: Literal["four_hours", "midnight"]
    started_at: datetime
    expected_end: datetime | None
    ended_at: datetime | None = None


def _view(row, reference):
    reason, resolved_at, end = row["timer_check_reason"], row["timer_check_resolved_at"], row["ended_at"]
    if end is None:
        deadline = deadline_for(row, reference)
        if deadline:
            end = deadline.ended_at
            if deadline.reason == "midnight":
                reason, resolved_at = "midnight", None
        elif four_hour_due(row, reference) is not None:
            reason = "four_hours"
    if not reason or resolved_at is not None:
        return None
    start = parse_iso_datetime(row["started_at"])
    assert start is not None
    midnight_limit = midnight_after(start) - timedelta(seconds=1)
    actual_end = parse_iso_datetime(end)
    return {
        "id": row["id"],
        "date": row["plan_date"],
        "task_title": row["task_title"],
        "label_name": row["label_name"],
        "reason": reason,
        "started_at": local_iso(start),
        "ended_at": local_iso(actual_end) if actual_end else None,
        "latest_end": local_iso(min(reference, actual_end or midnight_limit, midnight_limit)),
    }


@router.get("")
def pending_timer_checks(request: Request):
    reference = parse_iso_datetime(now_iso())
    assert reference is not None
    with db_session(request) as connection:
        rows = connection.execute(
            CHECK_ROWS + """ WHERE s.ended_at IS NULL
                OR (s.timer_check_reason IS NOT NULL AND s.timer_check_resolved_at IS NULL)
                ORDER BY s.started_at, s.id"""
        )
        return {"items": [item for row in rows if (item := _view(row, reference)) is not None]}


@router.post("/{segment_id}")
def resolve_timer_check(segment_id: int, payload: CheckResolution, request: Request):
    with db_session(request) as connection:
        begin_immediate(connection)
        now = now_iso()
        reference = parse_iso_datetime(now)
        assert reference is not None
        settle_due(connection, reference)
        row = connection.execute(CHECK_ROWS + " WHERE s.id=?", (segment_id,)).fetchone()
        view = _view(row, reference) if row else None
        expected_end = local_iso(payload.expected_end) if payload.expected_end else None
        if (not view or payload.reason != view["reason"] or local_iso(payload.started_at) != view["started_at"]
                or expected_end != view["ended_at"]):
            raise HTTPException(409, "这段计时已变化，请重新核对")
        if payload.action == "correct" and payload.ended_at is None:
            raise HTTPException(422, "请选择实际结束时间")
        if payload.action != "correct" and payload.ended_at is not None:
            raise HTTPException(422, "仅修正计时时可提交结束时间")

        if payload.action == "confirm":
            connection.execute(
                "UPDATE task_execution_segments SET timer_check_resolved_at=? WHERE id=?", (now, segment_id),
            )
            cancel_reminders(connection, segment_id)
        else:
            if payload.action == "correct":
                assert payload.ended_at is not None
                end = local_iso(payload.ended_at)
                if not view["started_at"] < end <= view["latest_end"]:
                    raise HTTPException(422, "结束时间须晚于开始，并在本段可核对的时间内")
                check_segment_overlap(connection, row["plan_date"], row["task_id"], row["started_at"], end,
                                      skip_segment_id=segment_id)
                cancel_reminders(connection, segment_id)
                connection.execute(
                    """UPDATE task_execution_segments SET ended_at=?, auto_stop_at=NULL, stopped_automatically=0,
                       stop_reason='review_adjusted', timer_check_resolved_at=? WHERE id=?""", (end, now, segment_id),
                )
            else:
                connection.execute("DELETE FROM task_execution_segments WHERE id=?", (segment_id,))
            connection.execute("UPDATE plans SET status='approved' WHERE id=? AND status='submitted'", (row["plan_id"],))
            sync_plan_tasks_to_db(connection, row["plan_id"])
        return {"date": row["plan_date"], "action": payload.action}
