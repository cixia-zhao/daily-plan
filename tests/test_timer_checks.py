import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime

import pytest
from fastapi import HTTPException

from app.services.auto_stop import dispatch_auto_stops
from app.services.reminders import dispatch_due
from test_review_workspace import client_for, plan_for

DAY = "2026-12-10"
NEXT = "2026-12-11"
EXEC = f"/api/daily-execution/{DAY}"


@pytest.fixture
def clocked(tmp_path, monkeypatch):
    clock = [datetime.fromisoformat(f"{DAY}T08:00:00+08:00")]
    monkeypatch.setattr("app.api._now_iso", lambda: clock[0].isoformat())
    monkeypatch.setattr("app.services.reminders.utc_now", lambda: clock[0])
    client = client_for(tmp_path)
    task_id = plan_for(client, DAY)["tasks"][0]["id"]

    def at(time, day=DAY):
        clock[0] = datetime.fromisoformat(f"{day}T{time}+08:00")
        return clock[0]

    return client, task_id, at


def body(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def checks(client):
    return body(client.get("/api/timer-checks"))["items"]


def resolve(client, row, action, end=None, status=200):
    return body(client.post(f"/api/timer-checks/{row['id']}", json={
        "reason": row["reason"], "started_at": row["started_at"], "expected_end": row["ended_at"],
        "action": action, "ended_at": end,
    }), status)


def dump(client):
    with closing(sqlite3.connect(client.app.state.database_path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        return list(db.iterdump())


def start(client, task, label=None):
    endpoint = "/labels/start" if label else "/tasks/start"
    request = {"task_id": task, **({"label_id": label} if label else {})}
    return body(client.post(EXEC + endpoint, json=request))["active_segment"]


def test_four_hours_projects_without_writes_sends_once_and_keeps_counting(clocked):
    client, task, at = clocked
    initial = start(client, task)
    path = client.app.state.database_path
    at("11:59:59")
    assert checks(client) == []
    moment = at("12:00:00")
    before = dump(client)
    review, = checks(client)
    assert review["reason"] == "four_hours" and review["ended_at"] is None
    assert dump(client) == before
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: dispatch_auto_stops(path, now=moment), range(2)))
    sent = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: dispatch_due(path, sent.append, now=moment), range(2)))
    notification, = sent
    assert notification["kind"] == "four_hours"

    resolve(client, review, "confirm")
    moment = at("13:00:00")
    dispatch_auto_stops(path, now=moment)
    assert dispatch_due(path, sent.append, now=moment) == 0 and checks(client) == []
    current = body(client.get(EXEC))["active_segment"]
    assert current["id"] == initial["id"] and current["seconds"] == 5 * 3600
    moment = at("00:00:00", NEXT)
    midnight, = checks(client)
    assert midnight["id"] == initial["id"] and midnight["reason"] == "midnight"
    resolve(client, review, "confirm", status=409)


@pytest.mark.parametrize("action", ("confirm", "correct", "delete"))
def test_midnight_is_silent_projected_until_persisted_and_can_be_reviewed(clocked, action):
    client, task, at = clocked
    at("21:00:00")
    start(client, task, "interrupt_meal")
    at("23:59:59")
    assert checks(client) == []
    cutoff = at("00:00:00", NEXT)
    before = dump(client)
    pending, = checks(client)
    assert pending["reason"] == "midnight"
    assert pending["ended_at"] == pending["latest_end"] == f"{DAY}T23:59:59"
    state = body(client.get(EXEC))
    assert state["active_segment"] is None and state["segments"][0]["stop_reason"] == "midnight"
    assert body(client.get(f"/api/daily-execution/{NEXT}"))["segments"] == []
    assert client.get(f"/api/weekly-review?anchor_date={DAY}").status_code == 200
    assert dump(client) == before
    path = client.app.state.database_path
    assert dispatch_auto_stops(path, now=cutoff) == 1
    sent = []
    assert dispatch_due(path, sent.append, now=cutoff) == 0 and not sent
    assert checks(client) == [pending]
    end = f"{DAY}T21:30:00" if action == "correct" else None
    resolve(client, pending, action, end)
    assert checks(client) == []
    segments = body(client.get(EXEC))["segments"]
    if action == "delete":
        assert not segments
    else:
        assert segments[0]["ended_at"] == (end or f"{DAY}T23:59:59")
    resolve(client, pending, "delete", status=409)


def test_earlier_stop_and_recalculation_with_overlap_checks(clocked, monkeypatch):
    client, task, at = clocked
    once = start(client, task)
    body(client.put(EXEC + "/auto-stop", json={"segment_id": once["id"], "due_at": f"{DAY}T12:00:00"}))
    at("12:00:00")
    assert dispatch_auto_stops(client.app.state.database_path) == 1
    assert checks(client) == []
    active = start(client, task)
    at("16:10:00")
    dispatch_auto_stops(client.app.state.database_path)
    review, = checks(client)
    prior = dump(client)
    resolve(client, review, "correct", f"{DAY}T16:10:01", status=422)
    resolve(client, review, "correct", f"{NEXT}T00:00:00", status=422)
    with monkeypatch.context() as patch:
        def conflict(*args, **kwargs):
            raise HTTPException(409, "模拟时间重叠")

        patch.setattr("app.api._assert_no_segment_overlap", conflict)
        resolve(client, review, "correct", f"{DAY}T12:30:00", status=409)
    assert dump(client) == prior
    resolve(client, review, "correct", f"{DAY}T12:30:00")
    result = body(client.get(EXEC))
    assert result["active_segment"] is None
    assert result["segments"][-1]["id"] == active["id"]
    assert result["segments"][-1]["seconds"] == 1800
    assert result["time_summary"]["categories"]["learning"] == 4 * 3600 + 1800
