import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import hash_password
from app.main import create_app

DAY = "2026-12-08"
TOMORROW = "2026-12-09"
IMPORT = "/api/hub/import"
EXECUTION = f"/api/daily-execution/{DAY}"


@pytest.fixture(autouse=True)
def freeze_day(monkeypatch):
    monkeypatch.setattr("app.services.clock.now_local",
                        lambda: datetime.fromisoformat(f"{DAY}T12:00:00+08:00"))
    monkeypatch.setenv("PLAN_HUB_API_URL", "")


@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(database_path=tmp_path / "hub-tests.db", runtime_mode="development",
                                 disable_ai=True, disable_notifications=True))


def hub_item(item_id=1, **extra):
    return {"hub_item_id": item_id, "hub_block_id": item_id + 200,
            "title": "整理考点 100% #1 & 复核", "goal": "归纳三章", "bucket": "B",
            "scheduled_date": DAY, "slot": 2} | extra


def payload(*items, mode="add", day=DAY):
    return {"date": day, "items": list(items), "mode": mode, "request_id": str(uuid4())}


def body(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def dump(client):
    with closing(sqlite3.connect(client.app.state.database_path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        return list(db.iterdump())


def test_private_execution_redirect_preserves_all_query_fields_and_never_writes(tmp_path):
    app = create_app(database_path=tmp_path / "auth.db", runtime_mode="production",
                     auth_password_hash=hash_password("temporary-test-password"),
                     session_secret="temporary-test-session-secret-for-hub", disable_ai=True, disable_notifications=True)
    client = TestClient(app, base_url="https://testserver")
    before = dump(client)
    query = {"from_hub": "1", **hub_item(scheduled_date=TOMORROW, goal="请核对 & 确认 <稿>")}
    response = client.get("/execute", params=query, follow_redirects=False)
    assert response.status_code == 303
    next_path, = parse_qs(urlsplit(response.headers["location"]).query)["next"]
    assert {key: values[0] for key, values in parse_qs(urlsplit(next_path).query).items()} == {
        key: str(value) for key, value in query.items()
    }
    logged_in = client.post("/login", data={"next": next_path, "password": "temporary-test-password"}, follow_redirects=False)
    assert logged_in.status_code == 303 and logged_in.headers["location"] == next_path
    response = client.get(next_path)
    transferred = json.loads(re.search(r'id="hub-execution-item" type="application/json">(.*?)</script>', response.text).group(1))
    assert transferred == hub_item(scheduled_date=TOMORROW, goal=query["goal"])
    assert body(client.get("/api/hub/context?hub_item_id=1"))["active"] is None
    assert dump(client) == before


def test_schedule_uses_bounded_get_and_degrades_without_writes(client, monkeypatch):
    monkeypatch.setenv("PLAN_HUB_API_URL", "http://hub.test/api/daily-schedule")
    captured = []
    reply = {"date": DAY, "items": [hub_item(slot_label="3–4", done=False)]}

    def respond(request):
        captured.append((request.method, str(request.url), request.content))
        return httpx.Response(200, json=reply)

    original_client = httpx.Client
    monkeypatch.setattr("app.services.hub_bridge.httpx.Client",
                        lambda **kwargs: original_client(transport=httpx.MockTransport(respond), **kwargs))
    before = dump(client)
    results = body(client.get("/api/hub/schedule"))
    assert results["items"][0]["task_id"] is None
    assert captured == [("GET", f"http://hub.test/api/daily-schedule?date={DAY}", b"")]
    reply["items"][0]["scheduled_date"] = TOMORROW
    assert body(client.get("/api/hub/schedule")) == {"date": DAY, "items": [], "unavailable": True}
    monkeypatch.setenv("PLAN_HUB_API_URL", "")
    assert body(client.get("/api/hub/schedule"))["items"] == []
    assert len(captured) == 2
    assert dump(client) == before


def test_first_import_deduplicates_slots_and_remembers_custom_category(client, monkeypatch):
    settings = body(client.get("/api/settings"))
    custom = "custom_final_review"
    settings = body(client.put("/api/settings", json=settings | {
        "main_project_categories": [custom, "english"],
        "task_titles": settings["task_titles"] | {custom: "期末复习"},
        "draft_main_minutes_by_category": {custom: 60, "english": 30},
    }))
    first = hub_item(scheduled_date=TOMORROW, category=custom)
    same_item = hub_item(hub_block_id=777, slot=5, category=custom)
    other = hub_item(2, title="独立整理", goal=None)
    request = payload(first, same_item, other)
    result = body(client.post(IMPORT, json=request))
    assert result["plan"]["status"] == "approved"
    assert all(task["estimated_minutes"] == 0 for task in result["tasks"])
    assert [task["category"] for task in result["tasks"][:2]] == [custom, "english"]
    imported = [task for task in result["tasks"] if task["source"] == "hub"]
    assert len(imported) == 2
    assert (imported[0]["category"], imported[0]["title"], imported[0]["hub_block_id"]) == (custom, first["title"], 201)
    assert imported[0]["hub_scheduled_date"] == TOMORROW
    assert imported[1]["category"] == "hub_independent"
    assert body(client.post(IMPORT, json=request))["tasks"] == result["tasks"]
    assert body(client.get("/api/settings"))["task_titles"] == settings["task_titles"]
    monkeypatch.setattr("app.routers.hub_bridge.today_iso", lambda: TOMORROW)
    remembered = body(client.get("/api/hub/context?hub_item_id=1"))
    assert (remembered["task_id"], remembered["category"]) == (None, custom)


def test_add_preserves_timer_then_confirmed_start_switches_and_retries_safely(client, monkeypatch):
    def at(time):
        monkeypatch.setattr("app.api._now_iso", lambda: f"{DAY}T{time}")

    at("12:00:00")
    draft = body(client.post("/api/daily-plans/draft", json={
        "date": DAY, "energy": "normal", "day_type": "normal", "target_minutes": {"math": 35},
    }), 201)
    added = body(client.post(IMPORT, json=payload(hub_item(category="english"))))
    assert added["plan"]["status"] == "approved"
    math = next(task for task in draft["tasks"] if task["category"] == "math" and not task["is_sub"])
    assert next(task for task in added["tasks"] if task["id"] == math["id"])["estimated_minutes"] == 35
    first = body(client.post(EXECUTION + "/tasks/start", json={"task_id": math["id"]}))["active_segment"]
    solo = hub_item(2, title="独立练习")
    unchanged = body(client.post(IMPORT, json=payload(solo)))
    assert unchanged["active_segment"]["id"] == first["id"]
    at("12:01:00")
    request = payload(hub_item(category="english"), mode="start")
    changed = body(client.post(IMPORT, json=request))
    assert changed["active_segment"]["task_title"] == hub_item()["title"]
    assert changed["segments"][0]["stop_reason"] == "switched"
    at("12:03:00")
    switched = body(client.post(IMPORT, json=payload(solo, mode="start")))
    retry = body(client.post(IMPORT, json=request))
    assert retry["active_segment"]["id"] == switched["active_segment"]["id"]
    assert len(retry["segments"]) == 3
    assert body(client.get("/api/hub/context?hub_item_id=1"))["category_locked"]
    body(client.post(IMPORT, json=payload(hub_item(category="math"))), 409)
    at("12:04:00")
    daily = body(client.get(f"/api/daily-review/{DAY}"))
    assert daily["time_summary"]["categories"]["learning"] == 240
    assert daily["english_seconds"] == 120 and daily["vocabulary_seconds"] == 0
    assert {task["task_title"] for task in daily["task_execution_board"]} >= {hub_item()["title"], solo["title"]}
    weekly = body(client.get(f"/api/weekly-review?anchor_date={DAY}"))
    by_category = {task["category"]: task for task in weekly["task_distribution"]}
    assert by_category["english"]["effective_seconds"] == 120
    assert by_category["hub_independent"]["effective_seconds"] == 60


def test_bulk_capacity_rolls_back_and_duplicate_requests_converge_under_lock(client):
    items = [hub_item(item_id) for item_id in range(1, 16)]
    before = dump(client)
    body(client.post(IMPORT, json=payload(*items)), 422)
    assert dump(client) == before
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _: client.post(IMPORT, json=payload(hub_item())), range(2)))
    assert all(response.status_code == 200 for response in responses)
    state = body(client.get(EXECUTION))
    assert len([task for task in state["tasks"] if task["source"] == "hub"]) == 1


def test_import_reopens_submitted_plan_and_delayed_retry_does_not_undo_reset(client):
    first = payload(hub_item())
    assert body(client.post(IMPORT, json=first))["plan"]["status"] == "approved"
    assert body(client.post(f"/api/daily-plans/{DAY}/submit"))["status"] == "submitted"
    assert body(client.post(IMPORT, json=first))["plan"]["status"] == "submitted"
    second = payload(hub_item(2))
    assert body(client.post(IMPORT, json=second))["plan"]["status"] == "approved"
    reset = body(client.delete(f"/api/daily-data/{DAY}"))
    body(client.post(IMPORT, json=second), 409)
    assert body(client.get(EXECUTION))["plan"] is None
    body(client.post(f"/api/daily-data/{DAY}/reset-snapshots/{reset['reset_snapshot']['id']}/restore"))
    tasks = body(client.get(EXECUTION))["tasks"]
    assert {task["hub_item_id"] for task in tasks if task["source"] == "hub"} == {1, 2}


def test_context_and_stale_draft_guard(client):
    context = "/api/hub/context?hub_item_id=1"
    initial = body(client.get(context))
    assert initial["plan_status"] == "new"
    body(client.post("/api/daily-plans/draft", json={
        "date": DAY, "energy": "normal", "day_type": "normal", "target_minutes": {"math": 35},
    }), 201)
    draft = body(client.get(context))
    assert draft["plan_status"] == "draft"
    before = dump(client)
    request = payload(hub_item()) | {"expected_status": "new"}
    assert client.post(IMPORT, json=request).status_code == 409
    assert dump(client) == before
    request["expected_status"] = "draft"
    result = body(client.post(IMPORT, json=request))
    assert result["hub_remaining"] == draft["remaining"] - 1
    assert body(client.get(context))["current_goal"] == hub_item()["goal"]
    assert body(client.post(IMPORT, json=request))["hub_remaining"] == result["hub_remaining"]
