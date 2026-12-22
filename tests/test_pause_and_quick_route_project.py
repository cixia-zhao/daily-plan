import json
import sqlite3
from datetime import date, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.database import connect
from app.main import create_app
from app.services.auto_stop import dispatch_auto_stops
from app.services.clock import now_iso, parse_iso_datetime, today_iso
from test_review_workspace import plan_for


@pytest.fixture
def client(tmp_path):
    app = create_app(
        database_path=tmp_path / "test.db", backup_dir=tmp_path / "backups",
        runtime_mode="development", disable_ai=True, disable_notifications=True,
    )
    return TestClient(app)


@pytest.fixture
def execution(client, monkeypatch):
    day = today_iso()

    def at(time):
        monkeypatch.setattr("app.api._now_iso", lambda: f"{day}T{time}")

    at("09:00:00")
    tasks = plan_for(client, day)["tasks"]
    return day, f"/api/daily-execution/{day}", tasks, at


def result(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def dump(client):
    with sqlite3.connect(client.app.state.database_path) as db:
        return list(db.iterdump())


def start(client, path, task, label=None):
    return result(client.post(f"{path}/tasks/start", json={"task_id": task["id"], "label_id": label}))["active_segment"]


def pause_selector(paused):
    return {key: paused[key] for key in ("paused_segment_id", "focus_group_id")}


def edit_segment(client, path, segment, **changes):
    body = {key: segment[key] for key in ("task_id", "segment_kind", "label_id", "started_at", "ended_at")}
    return client.put(f"{path}/segments/{segment['id']}", json=body | changes)


def test_pause_read_only_resume_and_review_keep_the_gap(client, execution):
    day, path, tasks, at = execution
    first = start(client, path, tasks[0], "effective_math_course")
    assert first["focus_group_id"].startswith("fg_") and first["stop_reason"] is None
    at("09:02:12")
    paused = result(client.post(f"{path}/pause", json={
        "segment_id": first["id"], "started_at": first["started_at"], "elapsed_seconds": 125,
    }))
    assert paused["active_segment"] is None
    assert paused["segments"][0]["stop_reason"] == "paused"
    assert paused["paused_focus"] == {
        "focus_group_id": first["focus_group_id"], "paused_segment_id": first["id"],
        "task_id": tasks[0]["id"], "task_title": tasks[0]["title"], "category": tasks[0]["category"],
        "label_id": first["label_id"], "label_name": first["label_name"],
        "paused_at": f"{day}T09:02:05+08:00", "segment_seconds": 125,
        "group_effective_seconds": 125, "segment_count": 1,
    }

    before = dump(client)
    at("09:32:10")
    assert result(client.get(path)) == paused
    assert result(client.get(f"/api/daily-review/{day}"))["main_actual_seconds"] == 125
    assert result(client.get(f"/api/weekly-review?anchor_date={day}"))["actual_seconds"] == 125
    redirect = client.get("/return-today", follow_redirects=False)
    assert (redirect.status_code, redirect.headers["location"]) == (303, f"/execute?date={day}")
    assert dump(client) == before

    selector = pause_selector(paused["paused_focus"])
    result(client.post(f"{path}/resume", json=selector | {"focus_group_id": "fg_stale"}), 409)
    resumed = result(client.post(f"{path}/resume", json=selector))
    second = resumed["active_segment"]
    assert resumed["paused_focus"] is None and second["id"] != first["id"]
    assert second["focus_group_id"] == first["focus_group_id"]
    assert second["label_name"] == first["label_name"]
    assert second["started_at"] == f"{day}T09:32:10"
    at("09:35:15")
    state = result(client.post(f"{path}/pause"))
    paused = state["paused_focus"]
    assert (paused["segment_seconds"], paused["group_effective_seconds"], paused["segment_count"]) == (185, 310, 2)
    assert [s["seconds"] for s in state["segments"]] == [125, 185]
    assert state["time_summary"]["recorded_seconds"] == 310
    daily = result(client.get(f"/api/daily-review/{day}"))
    weekly = result(client.get(f"/api/weekly-review?anchor_date={day}"))
    assert (daily["main_actual_seconds"], weekly["actual_seconds"], weekly["effective_ratio"]) == (310, 310, 1.0)


def test_stopping_running_and_paused_timers(client, execution):
    day, path, tasks, at = execution
    first = start(client, path, tasks[0])
    at("09:01:00")
    stopped = result(client.post(f"{path}/stop"))
    assert stopped["segments"][0]["stop_reason"] == "stopped"
    assert stopped["active_segment"] is None and stopped["paused_focus"] is None

    second = start(client, path, tasks[0])
    at("09:02:00")
    paused = result(client.post(f"{path}/pause"))["paused_focus"]
    assert paused["focus_group_id"] != first["focus_group_id"]
    selector = pause_selector(paused)
    result(client.post(f"{path}/stop", json=selector | {"focus_group_id": "fg_stale"}), 409)
    finished = result(client.post(f"{path}/stop", json=selector))
    assert finished["paused_focus"] is None and len(finished["segments"]) == 2
    assert finished["segments"][-1]["stop_reason"] == "paused"
    before = dump(client)
    assert result(client.post(f"{path}/stop", json=selector)) == finished
    assert dump(client) == before
    result(client.post(f"{path}/resume", json=selector), 409)
    redirect = client.get("/return-today", follow_redirects=False)
    assert redirect.headers["location"] == f"/execute?date={day}"

    third = start(client, path, tasks[0])
    assert third["focus_group_id"] not in (first["focus_group_id"], second["focus_group_id"])
    assert result(client.post(f"{path}/stop", json=selector))["active_segment"]["id"] == third["id"]


@pytest.mark.parametrize(
    ("elapsed_seconds", "already_settled", "end_time", "reason"),
    [(595, False, "09:09:55", "stopped"), (600, False, "09:10:00", "auto_stop"),
     (595, True, "09:10:00", "auto_stop")],
)
def test_scoped_stop_uses_click_before_deadline_if_still_open(
    client, execution, monkeypatch, elapsed_seconds, already_settled, end_time, reason,
):
    day, path, tasks, at = execution
    first = start(client, path, tasks[0])
    result(client.put(f"{path}/auto-stop", json={"segment_id": first["id"], "due_at": f"{day}T09:10:00"}))
    at("09:10:02")
    settled_at = parse_iso_datetime(f"{day}T09:10:02")
    monkeypatch.setattr("app.routers.deps.dispatch_auto_stops", lambda db: dispatch_auto_stops(db, now=settled_at))
    if already_settled:
        assert dispatch_auto_stops(client.app.state.database_path, now=settled_at) == 1
    before = dump(client)

    payload = {"segment_id": first["id"], "started_at": first["started_at"], "elapsed_seconds": elapsed_seconds}
    state = result(client.post(f"{path}/stop", json=payload))
    closed, = state["segments"]
    assert state["active_segment"] is None and state["paused_focus"] is None
    assert (closed["id"], closed["ended_at"], closed["stop_reason"]) == (first["id"], f"{day}T{end_time}", reason)
    assert closed["stopped_automatically"] == (reason == "auto_stop")
    if already_settled:
        assert dump(client) == before


def test_overdue_timer_projects_read_only_and_auto_stop_wins_pause(client, execution):
    day, path, tasks, at = execution
    first = start(client, path, tasks[0])
    result(client.put(f"{path}/auto-stop", json={"segment_id": first["id"], "due_at": f"{day}T09:10:00"}))
    at("09:11:00")
    before = dump(client)
    for url in (path, f"/api/daily-review/{day}", f"/api/weekly-review?anchor_date={day}", "/return-today"):
        assert client.get(url, follow_redirects=False).status_code in (200, 303)
    projected = result(client.get(path))
    assert projected["active_segment"] is None and projected["paused_focus"] is None
    assert projected["segments"][0]["stop_reason"] == "auto_stop"
    assert projected["segments"][0]["seconds"] == 600
    assert dump(client) == before

    paused = result(client.post(f"{path}/pause", json={
        "segment_id": first["id"], "started_at": first["started_at"], "elapsed_seconds": 500,
    }))
    assert paused == projected
    with connect(client.app.state.database_path) as db:
        row = db.execute("SELECT ended_at, stop_reason, pause_resolved_at FROM task_execution_segments").fetchone()
        assert tuple(row) == (f"{day}T09:10:00", "auto_stop", None)


def test_starts_resolve_pause_and_reject_invalid_transitions(client, execution):
    _, path, tasks, at = execution
    result(client.post(f"{path}/pause"), 409)
    first = start(client, path, tasks[0])
    result(client.post(f"{path}/resume", json={}), 409)
    at("09:05:00")
    result(client.post(f"{path}/pause", json={
        "segment_id": first["id"], "started_at": f"{first['plan_date']}T08:59:00", "elapsed_seconds": 10,
    }), 409)
    pausing = result(client.post(f"{path}/pause"))
    other = start(client, path, tasks[1])
    assert other["focus_group_id"] != pausing["paused_focus"]["focus_group_id"]
    assert result(client.get(path))["paused_focus"] is None

    at("09:10:00")
    pausing = result(client.post(f"{path}/pause"))
    state = result(client.post(f"{path}/labels/start", json={"label_id": "counted_game"}))
    assert state["paused_focus"] is None
    assert state["active_segment"]["task_id"] == tasks[1]["id"]
    assert state["active_segment"]["focus_group_id"] is None
    result(client.post(f"{path}/pause"), 409)
    result(client.post(f"{path}/resume", json=pause_selector(pausing["paused_focus"])), 409)
    at("09:15:00")
    third = start(client, path, tasks[0])
    state = result(client.get(path))
    assert state["segments"][-2]["stop_reason"] == "switched"
    assert state["active_segment"]["id"] == third["id"]


def test_resume_checks_word_choice_and_other_dates(client, execution):
    day, path, tasks, at = execution
    english = next(task for task in tasks if task["category"] == "english")
    first = start(client, path, english, "effective_english_words")
    at("09:02:00")
    paused = result(client.post(f"{path}/pause"))["paused_focus"]
    selector = pause_selector(paused)
    result(client.post(f"{path}/vocabulary", json={"minutes": 5, "duplicate_choice": "manual"}), 201)

    other_day = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    other = plan_for(client, other_day)["tasks"][0]
    other_path = f"/api/daily-execution/{other_day}"
    at("09:03:00")
    start(client, other_path, other)
    result(client.post(f"{path}/resume", json=selector | {"duplicate_choice": "both"}), 409)
    at("09:04:00")
    result(client.post(f"{other_path}/stop"))
    future_end = f"{day}T09:06:00"
    result(client.post(f"{other_path}/segments", json={
        "task_id": other["id"], "segment_kind": "effective",
        "started_at": f"{day}T09:05:00", "ended_at": future_end,
    }))
    before = dump(client)
    result(client.post(f"{path}/resume", json=selector), 409)
    result(client.post(f"{path}/resume", json=selector | {"duplicate_choice": "both"}), 409)
    assert dump(client) == before
    at("09:06:00")
    resumed = result(client.post(f"{path}/resume", json=selector | {"duplicate_choice": "both"}))
    assert resumed["active_segment"]["focus_group_id"] == first["focus_group_id"]
    assert resumed["active_segment"]["included"] and resumed["segments"][0]["included"]


@pytest.mark.parametrize("correction_path", ["quick-corrections", "time-corrections"])
def test_learning_correction_and_undo_preserve_group(client, execution, correction_path):
    _, path, tasks, at = execution
    original = start(client, path, tasks[0], "effective_math_course")
    at("09:10:00")
    options = {"time_category": "life"} if correction_path == "quick-corrections" else {"label_id": "quick_life"}
    split = result(client.post(f"{path}/{correction_path}", json={
        "request_id": uuid4().hex, "source_segment_id": original["id"], "minutes": 2,
    } | options))
    left, activity, right = split["segments"]
    assert left["stop_reason"] == activity["stop_reason"] == "correction"
    assert activity["focus_group_id"] is None
    assert left["focus_group_id"] == right["focus_group_id"] == original["focus_group_id"]
    at("09:11:00")
    paused = result(client.post(f"{path}/pause"))["paused_focus"]
    assert (paused["group_effective_seconds"], paused["segment_count"]) == (540, 2)
    restored = result(client.delete(f"{path}/segments/{activity['id']}"))
    assert {s["focus_group_id"] for s in restored["segments"]} == {original["focus_group_id"]}
    paused = restored["paused_focus"]
    assert (paused["group_effective_seconds"], paused["segment_count"]) == (660, 3)


def test_undo_switch_accepts_pre_migration_snapshot(client, execution):
    _, path, tasks, at = execution
    source = result(client.post(f"{path}/labels/start", json={
        "task_id": tasks[0]["id"], "label_id": "counted_game",
    }))["active_segment"]
    at("09:10:00")
    switched = result(client.post(f"{path}/time-corrections", json={
        "request_id": uuid4().hex, "source_segment_id": source["id"], "minutes": 3, "mode": "switch",
    }))
    group_id = switched["active_segment"]["focus_group_id"]
    assert group_id and switched["segments"][1]["focus_group_id"] == group_id
    with connect(client.app.state.database_path) as db:
        raw = db.execute("SELECT original_state_json FROM execution_quick_corrections").fetchone()[0]
        snapshot = json.loads(raw)
        for row in (snapshot["original"], *snapshot["expected"].values()):
            for key in ("focus_group_id", "stop_reason", "pause_resolved_at"):
                row.pop(key)
        db.execute("UPDATE execution_quick_corrections SET original_state_json=?", (json.dumps(snapshot),))
    at("09:12:00")
    result(client.post(f"{path}/pause"))
    undone = result(client.delete(f"{path}/segments/{switched['correction_segment_id']}"))
    assert undone["active_segment"] is None and undone["paused_focus"] is None
    assert len(undone["segments"]) == 1
    assert undone["segments"][0]["focus_group_id"] is None
    assert undone["segments"][0]["seconds"] == 720


@pytest.mark.parametrize(
    ("stop_continuation", "end_time", "reason"),
    [(True, "09:12:00", "stopped"), (False, "09:15:00", "auto_stop")],
)
def test_undo_switch_reevaluates_deadline_only_for_running_continuation(
    client, execution, monkeypatch, stop_continuation, end_time, reason,
):
    day, path, tasks, at = execution
    monkeypatch.setattr(
        "app.routers.deps.dispatch_auto_stops", lambda db: dispatch_auto_stops(db, now=parse_iso_datetime(now_iso())),
    )
    source = result(client.post(f"{path}/labels/start", json={
        "task_id": tasks[0]["id"], "label_id": "counted_game",
    }))["active_segment"]
    result(client.put(f"{path}/auto-stop", json={"segment_id": source["id"], "due_at": f"{day}T09:15:00"}))
    at("09:10:00")
    switched = result(client.post(f"{path}/time-corrections", json={
        "request_id": uuid4().hex, "source_segment_id": source["id"], "minutes": 3, "mode": "switch",
    }))
    if stop_continuation:
        at("09:12:00")
        stopped = result(client.post(f"{path}/stop"))
        assert stopped["segments"][-1]["stop_reason"] == "stopped"

    at("09:17:00")
    undone = result(client.delete(f"{path}/segments/{switched['correction_segment_id']}"))
    restored, = undone["segments"]
    assert undone["active_segment"] is None and undone["paused_focus"] is None
    assert (restored["id"], restored["segment_kind"]) == (source["id"], source["segment_kind"])
    assert (restored["ended_at"], restored["stop_reason"]) == (f"{day}T{end_time}", reason)
    assert restored["stopped_automatically"] == (reason == "auto_stop")


def test_edit_and_delete_paused_anchor(client, execution):
    day, path, tasks, at = execution
    segment = start(client, path, tasks[0], "effective_math_course")
    at("09:05:00")
    paused = result(client.post(f"{path}/pause"))["segments"][0]
    resized = result(edit_segment(client, path, paused, ended_at=f"{day}T09:04:00"))
    assert resized["paused_focus"]["segment_seconds"] == 240
    assert resized["paused_focus"]["focus_group_id"] == segment["focus_group_id"]
    changed = result(edit_segment(client, path, resized["segments"][0], label_id="effective_math_practice"))
    assert changed["paused_focus"] is None
    assert changed["segments"][0]["focus_group_id"] is None

    another = start(client, path, tasks[0])
    at("09:10:00")
    result(client.post(f"{path}/pause"))
    deleted = result(client.delete(f"{path}/segments/{another['id']}"))
    assert deleted["paused_focus"] is None and len(deleted["segments"]) == 1
    result(client.post(f"{path}/resume", json={"paused_segment_id": another["id"]}), 409)


@pytest.mark.parametrize("legacy", [False, True])
def test_reset_restore_keeps_history_without_reviving_a_pause_or_timer(client, execution, legacy):
    day, path, tasks, at = execution
    first = start(client, path, tasks[0])
    at("09:05:00")
    if not legacy:
        result(client.post(f"{path}/pause"))
    reset_path = f"/api/daily-data/{day}"
    snapshot = result(client.delete(reset_path))["reset_snapshot"]
    assert result(client.get(path))["segments"] == []
    if legacy:
        with connect(client.app.state.database_path) as db:
            data = json.loads(db.execute("SELECT snapshot_json FROM daily_reset_snapshots").fetchone()[0])
            for key in ("focus_group_id", "stop_reason", "pause_resolved_at"):
                data["task_execution_segments"][0].pop(key)
            db.execute("UPDATE daily_reset_snapshots SET snapshot_json=?", (json.dumps(data),))
    at("09:15:00")
    result(client.post(f"{reset_path}/reset-snapshots/{snapshot['id']}/restore"))
    restored = result(client.get(path))
    assert restored["active_segment"] is None and restored["paused_focus"] is None
    segment, = restored["segments"]
    assert segment["seconds"] == 300 and segment["id"] == first["id"]
    if legacy:
        assert segment["stop_reason"] == "reset" and segment["focus_group_id"] is None
    else:
        assert segment["stop_reason"] == "paused" and segment["focus_group_id"] == first["focus_group_id"]
        with connect(client.app.state.database_path) as db:
            assert db.execute("SELECT pause_resolved_at FROM task_execution_segments").fetchone()[0] == f"{day}T09:15:00"


def draft(client, day):
    return result(request_draft(client, day), 201)


def request_draft(client, day):
    return client.post("/api/daily-plans/draft", json={
        "date": str(day), "energy": "normal", "day_type": "normal",
    })


def project_body(**changes):
    return {
        "request_id": str(uuid4()), "title": "  持久项目  ", "route": "main", "kind": "habit",
        "default_minutes": 25,
    } | changes


def set_main_project_count(client, count):
    settings = result(client.get("/api/settings"))
    categories = [f"custom_existing_{index}" for index in range(count)]
    result(client.put("/api/settings", json=settings | {
        "main_project_categories": categories,
        "task_titles": settings["task_titles"] | {key: key for key in categories},
    }))
    return categories


def test_quick_projects_are_atomic_durable_and_idempotent(client):
    day = date.fromisoformat(today_iso()) - timedelta(days=7)
    plan = plan_for(client, day)
    route = f"/api/daily-plans/{day}/route-projects"
    created = []
    for index, (route_name, kind, minutes) in enumerate([("main", "habit", 25), ("sub", "todo", 45)], start=1):
        payload = project_body(route=route_name, kind=kind, default_minutes=minutes)
        data = result(client.post(route, json=payload), 201)
        category, task, settings, state = (data[key] for key in ("category", "task", "settings", "execution"))
        assert category.startswith("custom_")
        assert task["category"] == category and task["title"] == "持久项目"
        assert (task["task_type"], task["estimated_minutes"], task["is_sub"], task["source"]) == (
            kind, minutes, route_name == "sub", "rule",
        )
        assert task["position"] == max(t["position"] for t in plan["tasks"]) + index
        assert task["id"] in {item["id"] for item in state["tasks"]}
        assert settings["custom_project_defaults"][category] == {"route": route_name, "kind": kind}
        assert settings["category_catalog"][category]["route"] == route_name
        assert settings["category_catalog"][category]["default_task_type"] == kind
        assert settings["default_target_minutes"][category] == minutes
        assert (category in settings["main_project_categories"]) == (route_name == "main")
        assert result(client.post(route, json=payload | {"title": "持久项目"})) == data
        result(client.post(route, json=payload | {"default_minutes": minutes + 1}), 409)
        result(client.post(f"/api/daily-plans/{day + timedelta(days=1)}/route-projects", json=payload), 409)
        created.append((payload, category, task["id"]))

    settings = result(client.get("/api/settings"))
    updated = result(client.put("/api/settings", json=settings))
    for key in (
        "custom_project_defaults", "category_catalog", "task_titles", "default_target_minutes",
        "main_project_categories",
    ):
        assert updated[key] == settings[key]
    assert settings["task_titles"][created[1][1]] == "持久项目"
    # An older settings client can omit metadata and the sub-project fields.
    legacy_input = {key: settings[key] for key in ("current_stage", "ai_project_weekly_frequency", "project_start_date")}
    legacy_input["task_titles"] = {"math": "高等数学"}
    round_trip = result(client.put("/api/settings", json=legacy_input))
    assert round_trip["custom_project_defaults"] == settings["custom_project_defaults"]
    assert round_trip["default_target_minutes"] == settings["default_target_minutes"]
    next_tasks = {task["category"]: task for task in draft(client, day + timedelta(days=1))["tasks"]}
    for payload, category, _ in created:
        task = next_tasks[category]
        assert (task["is_sub"], task["task_type"], task["estimated_minutes"]) == (
            payload["route"] == "sub", payload["kind"], payload["default_minutes"],
        )
    payload, _, task_id = created[-1]
    with connect(client.app.state.database_path) as db:
        db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
    result(client.post(route, json=payload), 409)


def test_quick_project_plan_statuses_and_validation(client):
    day = "2025-03-15"
    endpoint = f"/api/daily-plans/{day}"
    route = f"{endpoint}/route-projects"
    payload = project_body()
    result(client.post(route, json=payload), 404)
    draft(client, day)
    result(client.post(route, json=payload), 409)
    result(client.post(f"{endpoint}/approve"))
    result(client.post(f"{endpoint}/submit"))
    before = dump(client)
    for invalid in ({"title": " "}, {"title": "x" * 101}, {"default_minutes": 721}, {"default_minutes": False},
                    {"request_id": "bad-id"}, {"route": "other"}, {"kind": "other"}, {"extra": True}):
        result(client.post(route, json=payload | invalid), 422)
    assert dump(client) == before
    created = result(client.post(route, json=payload | {"default_minutes": 0}), 201)
    assert created["execution"]["plan"]["status"] == "approved"
    assert result(client.get(endpoint))["status"] == "approved"


def test_quick_project_caps_and_future_draft_priority(client):
    day = "2025-03-15"
    plan_for(client, day)
    route = f"/api/daily-plans/{day}/route-projects"
    set_main_project_count(client, 11)
    before = dump(client)
    assert "11" in result(client.post(route, json=project_body()), 422)["detail"]
    assert dump(client) == before

    main_categories = set_main_project_count(client, 10)
    saved_sub_projects = {
        result(client.post(route, json=project_body(route="sub")), 201)["category"]
        for _ in range(5)
    }
    assert len(result(client.get(f"/api/daily-plans/{day}"))["tasks"]) < 15
    before = dump(client)
    for route_name in ("main", "sub"):
        assert "15" in result(client.post(route, json=project_body(route=route_name)), 422)["detail"]
    assert dump(client) == before

    future_tasks = draft(client, "2025-03-16")["tasks"]
    assert len(future_tasks) == 15
    assert [task["category"] for task in future_tasks if not task["is_sub"]] == main_categories
    assert {task["category"] for task in future_tasks if task["is_sub"]} == saved_sub_projects

    set_main_project_count(client, 11)
    before = dump(client)
    detail = result(request_draft(client, "2025-03-17"), 422)["detail"]
    assert "15" in detail and "已保存" in detail
    assert dump(client) == before


@pytest.mark.parametrize("saved_sub_count", [3, 4])
def test_carryover_uses_only_capacity_left_after_saved_projects(client, saved_sub_count):
    day, next_day = "2025-03-15", "2025-03-16"
    plan_for(client, day)
    set_main_project_count(client, 11)
    route = f"/api/daily-plans/{day}/route-projects"
    projects = [
        result(client.post(route, json=project_body(route="sub", kind="todo")), 201)
        for _ in range(saved_sub_count)
    ]
    saved_categories = {project["category"] for project in projects}
    initial_tasks = draft(client, next_day)["tasks"]
    assert saved_categories <= {task["category"] for task in initial_tasks}
    with connect(client.app.state.database_path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT INTO carryovers(task_id,title,category,estimated_minutes) SELECT id,title,category,estimated_minutes FROM tasks WHERE id=?",(projects[0]["task"]["id"],))
    carryover = next(
        item for item in result(client.get("/api/carryovers")) if item["task_id"] == projects[0]["task"]["id"]
    )
    result(client.post(f"/api/carryovers/{carryover['id']}/resolve", json={
        "action": "reschedule", "target_date": next_day,
    }))

    if saved_sub_count == 4:
        before = dump(client)
        assert "待审项" in result(request_draft(client, next_day), 422)["detail"]
        assert dump(client) == before
    else:
        tasks = draft(client, next_day)["tasks"]
        assert len(tasks) == 15
        assert {task["category"] for task in tasks if task["is_sub"]} == saved_categories
        carried, = [task for task in tasks if task["source"] == "carryover"]
        assert carried["category"] == projects[0]["category"]


@pytest.mark.parametrize("include_stale_version", [True, False], ids=["outdated-version", "no-version"])
def test_stale_settings_cannot_drop_quick_created_main_project(client, include_stale_version):
    day = "2025-03-15"
    plan_for(client, day)
    stale = result(client.get("/api/settings"))
    created = result(client.post(f"/api/daily-plans/{day}/route-projects", json=project_body()), 201)
    category = created["category"]
    fresh = created["settings"]
    assert fresh["settings_version"] > stale["settings_version"]
    if not include_stale_version:
        stale.pop("settings_version")
    before = dump(client)
    result(client.put("/api/settings", json=stale | {"current_stage": "新阶段"}), 409)
    assert dump(client) == before
    assert category in {task["category"] for task in draft(client, "2025-03-16")["tasks"]}

    latest = result(client.get("/api/settings"))
    assert latest["settings_version"] == fresh["settings_version"]
    assert category in latest["main_project_categories"]
    updated = result(client.put("/api/settings", json=latest | {
        "current_stage": "新阶段",
        "main_project_categories": [item for item in latest["main_project_categories"] if item != category],
    }))
    assert updated["settings_version"] > fresh["settings_version"]
    assert updated["current_stage"] == "新阶段"
    assert category not in updated["main_project_categories"]
    assert category not in {task["category"] for task in draft(client, "2025-03-17")["tasks"]}


def test_quick_project_rolls_back_settings_and_receipt_on_insert_failure(client):
    day = "2025-03-15"
    plan_for(client, day)
    endpoint = f"/api/daily-plans/{day}"
    result(client.post(f"{endpoint}/submit"))
    route = f"{endpoint}/route-projects"
    payload = project_body()
    with connect(client.app.state.database_path) as db:
        db.execute("""CREATE TRIGGER reject_route_task BEFORE INSERT ON tasks
                    BEGIN SELECT RAISE(ABORT, 'test task insertion failure'); END""")
    before = dump(client)
    with pytest.raises(sqlite3.IntegrityError, match="test task insertion failure"):
        client.post(route, json=payload)
    assert dump(client) == before
    with connect(client.app.state.database_path) as db:
        db.execute("DROP TRIGGER reject_route_task")
    result(client.post(route, json=payload), 201)
