from datetime import datetime, timedelta
from contextlib import contextmanager

import httpx
import pytest
from fastapi.testclient import TestClient

from app.database import connect, initialize
from app.main import create_app
from app.services import clock, routine_delivery as delivery
from test_review_workspace import plan_for, record


@pytest.fixture
def client(tmp_path, monkeypatch):
    when = datetime(2026, 12, 21, 15, 0, tzinfo=clock.APP_TIMEZONE)
    monkeypatch.setattr(clock, "now_local", lambda: when)
    monkeypatch.setenv("DAILY_PLAN_INTERNAL_TOKEN", "test-only")
    app = create_app(database_path=tmp_path / "preview.db", disable_ai=True, disable_notifications=True)
    return TestClient(app, client=("127.0.0.1", 12345))


def advance(monkeypatch, days):
    when = clock.now_local()+timedelta(days=days)
    monkeypatch.setattr(clock, "now_local", lambda: when)


def body(response):
    assert response.is_success, response.text
    return response.json()


def create(client, title, mode="once_date", **kwargs):
    return body(client.post("/api/routines", json={"rule":dict(title=title,schedule_type=mode,**kwargs)}))["id"]


def items(client, offset=0):
    day = clock.today_date()+timedelta(days=offset)
    return {x["id"]:x for x in body(client.get(f"/api/routines?day={day}"))["items"]}


def mark(client, rid, status="done", **kwargs):
    return body(client.post(f"/api/routines/{rid}/check", json=dict(day=clock.today_iso(),status=status,**kwargs)))


def dump(client):
    with connect(client.app.state.database_path) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] != "wal"
        assert db.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        return list(db.iterdump())


def test_calendar_and_readonly(client,monkeypatch):
    before = dump(client)
    initialize(client.app.state.database_path)
    assert dump(client)==before
    once=create(client,"仅一次")
    daily=create(client,"整理","daily")
    weekly=create(client,"周一","weekly",weekdays=[1])
    fixed=create(client,"固定","every_n_days",interval=4)
    rolling=create(client,"顺延","every_n_days",interval=4,from_completion=True)
    free=create(client,"运动训练","weekly_goal",kind="habit",weekly_goal=2,smart=True,remind_time="15:00")
    assert {once,daily,weekly,fixed,rolling,free} <= items(client).keys()
    assert not {once,weekly,fixed} & items(client,1).keys()
    assert fixed in items(client,4) and weekly in items(client,7)
    assert not delivery.ready(items(client)[free],clock.today_date())
    assert delivery.ready(items(client,5)[free],clock.today_date()+timedelta(days=5))
    mark(client,free)
    mark(client,free)
    mark(client,once,move="2026-12-24",status="pending")
    assert once in items(client,3) and once not in items(client,1)
    advance(monkeypatch,1)
    mark(client,rolling)
    mark(client,free)
    assert rolling not in items(client,3) and rolling in items(client,4)
    assert items(client)[free]["week_count"]==2
    assert not delivery.ready(items(client,5)[free],clock.today_date()+timedelta(days=5))
    assert items(client,6)[free]["week_count"]==0
    body(client.post("/api/routines",json={"id":daily,"rule":{"title":"新名","enabled":False,"schedule_type":"daily"}}))
    assert items(client,-1)[daily]["title"]=="整理" and daily not in items(client)
    before=dump(client)
    items(client,6)
    client.get("/return-today")
    week=body(client.get("/api/weekly-review?anchor_date=2026-12-22"))
    group=next(g for g in week["routine_summary"]["groups"] if g["id"]==free)
    assert group["total"]==group["done"]==2
    assert dump(client)==before


def test_internal_api_and_check(client):
    day=clock.today_iso()
    task=plan_for(client,day)["tasks"][0]
    record(client,day,task,"09:55:00","10:05:00","counted_label","counted_game")
    url=f"/api/tasks/{task['id']}/check"
    state=body(client.post(url,json={"day":day,"minutes":11}))
    assert state["tasks"][0]["completed"] and state["task_execution_board"][0]["perfect"]
    assert not state["duration_records"]
    rid=state["manual_records"][0]["id"]
    assert client.post(url,json={"day":day,"start":"09:58","end":"10:08","record_id":rid}).status_code==409
    state=body(client.post(url,json={"day":day,"minutes":5,"record_id":rid}))
    assert state["tasks"][0]["actual_minutes"]==5 and state["tasks"][0]["completed"]
    assert not state["task_execution_board"][0]["perfect"]
    rid=state["manual_records"][0]["id"]
    state=body(client.post(url,json={"day":day,"start":"08:00","end":"08:05","record_id":rid}))
    assert not state["manual_records"] and state["tasks"][0]["actual_minutes"]==5
    headers={"Authorization":"Bearer test-only"}
    path="/api/mcp/routines-bundle"
    assert client.get("/api/routines",headers={"Authorization":"Bearer wrong"}).status_code==401
    assert client.post(path,json={}).status_code==401
    assert TestClient(client.app).post(path,json={},headers=headers).status_code==401
    before=dump(client)
    payload={"todos":["检查"],"rules":[{"rule":{"title":"打卡","schedule_type":"daily","detail":"私有清单"}}]}
    assert body(client.post(path,json=payload,headers=headers))["dry_run"]
    assert dump(client)==before
    payload.update(dry_run=False,idempotency_key="k")
    first=body(client.post(path,json=payload,headers=headers))
    assert first==body(client.post(path,json=payload,headers=headers))
    assert client.post(path,json=payload|{"todos":[]},headers=headers).status_code==409
    before=dump(client)
    snapshot=body(client.get("/api/mcp/day-snapshot?date="+day,headers=headers))
    assert snapshot["minutes"]["learning"]==5 and snapshot["minutes"]["distraction"]==10
    assert "私有清单" not in str(snapshot) and "records" not in snapshot
    timeline=body(client.get("/api/mcp/day-timeline?date="+day,headers=headers))
    assert len(timeline["records"])==2
    trends=body(client.get(f"/api/mcp/period-trends?start_date={day}&end_date={day}",headers=headers))
    assert trends["distraction_minutes_by_hour"]=={"9":5,"10":5}
    assert trends["days"][0]["counts"]==snapshot["counts"]
    assert dump(client)==before


@pytest.fixture
def closed(monkeypatch):
    from app.routers import deps
    active=[]
    @contextmanager
    def tracked(path):
        with connect(path) as db:
            active.append(db)
            try:
                yield db
            finally:
                active.remove(db)
    monkeypatch.setattr(delivery,"connect",tracked)
    monkeypatch.setattr(deps,"connect",tracked)
    return active


@pytest.mark.parametrize("failure",["timeout","500","ok"])
def test_hub(client,monkeypatch,closed,failure):
    calls=[]
    remote={"id":41,"title":"小事","status":"active","bucket":"A"}
    def fake(app,method,path,payload=None):
        assert not closed
        calls.append((method,path))
        if method=="POST":
            if len(calls)==2 and failure=="timeout":
                raise httpx.ReadTimeout("timeout")
            if len(calls)==2 and failure=="500":
                raise httpx.HTTPStatusError("error",request=httpx.Request("POST","https://example.invalid"),response=httpx.Response(500))
            remote.update(status="completed" if path.endswith("complete") else "active",updated_at="stamp",close_note="已在今日航线完成")
        return {"item":remote}
    monkeypatch.setattr(delivery,"hub",fake)
    payload={"hub_item_id":41,"rule":{"title":"小事"}}
    rid=body(client.post("/api/routines",json=payload))["id"]
    assert rid==body(client.post("/api/routines",json=payload))["id"]
    mark(client,rid)
    assert items(client)[rid]["status"]=="done"
    if failure!="ok":
        assert items(client)[rid]["sync"]=="failed"
        body(client.post(f"/api/routines/{rid}/retry"))
    assert items(client)[rid]["sync"]=="synced"
    mark(client,rid,"pending",reopen=True)
    assert calls[-1][1].endswith("/reopen")
    mark(client,rid)
    mark(client,rid,"pending")
    assert remote["status"]=="completed"
    advance(monkeypatch,1)
    delivery.dispatch(client.app)
    assert not any("bundle" in path for _,path in calls)


def test_transfer_and_reminders(client,monkeypatch,closed):
    calls=[]
    class Mock:
        channel="pushplus"
        def send(self,title,link):
            assert not closed
            calls.append((title,link))
    client.app.state.reminder_sender=Mock()
    def fake(app,method,path,payload=None):
        assert not closed
        if method=="GET":
            return {"due_check_items":[{"title":"不外发"}]}
        calls.append(payload)
        if sum(isinstance(c,dict) for c in calls)==1:
            raise httpx.ReadTimeout("unknown")
        return {"parent_id":99}
    monkeypatch.setattr(delivery,"hub",fake)
    monkeypatch.setenv("PLAN_HUB_PUBLIC_URL","https://example.invalid")
    body(client.post("/api/routines/options",json={"hub_time":"15:00"}))
    rid=create(client,"仅标题",detail="不外发",remind_time="14:59")
    create(client,"过期","daily",remind_time="14:40")
    mark(client,create(client,"已完成","daily",remind_time="14:59"))
    delivery.dispatch(client.app)
    delivery.dispatch(client.app)
    assert len(calls)==2 and "不外发" not in str(calls) and "仅标题" not in str(calls)
    advance(monkeypatch,1)
    delivery.dispatch(client.app)
    body(client.post(f"/api/routines/{rid}/retry"))
    requests=[x for x in calls if isinstance(x,dict)]
    assert len(requests)==2 and requests[0]==requests[1]
    assert requests[0]["parent"]=={"bucket":"A","title":"仅标题"}
    assert "不外发" not in str(requests)



def test_conflict_and_unknown_receipt(client,monkeypatch,closed):
    remote={"id":12,"title":"生活","bucket":"A","status":"active","updated_at":"first"}
    calls=[]
    def fake(app,method,path,payload=None):
        assert not closed
        if method=="POST":
            calls.append(path)
            remote.update(status="completed",close_note="已在今日航线完成",updated_at="second")
            raise httpx.ReadTimeout("unknown")
        return {"item":remote}
    monkeypatch.setattr(delivery,"hub",fake)
    rid=body(client.post("/api/routines",json={"hub_item_id":12,"rule":{"title":"生活"}}))["id"]
    mark(client,rid)
    assert items(client)[rid]["sync"]=="failed"
    body(client.post(f"/api/routines/{rid}/retry"))
    assert items(client)[rid]["sync"]=="synced"
    remote.update(updated_at="third")
    mark(client,rid,"pending",reopen=True)
    assert items(client)[rid]["sync"]=="failed"
    assert calls==["/api/items/12/complete"]


def test_ui_replay_and_legacy(client):
    from uuid import uuid4
    day=clock.today_iso()
    task=plan_for(client,day)["tasks"][0]
    data={"request_id":str(uuid4()),"rule":{"title":"一次"}}
    for _ in range(2):
        body(client.post("/api/routines",json=data))
    assert sum(x["title"]=="一次" for x in items(client).values())==1
    url=f"/api/tasks/{task['id']}/check"
    payload={"request_id":str(uuid4()),"day":day,"minutes":10}
    for _ in range(2):
        assert len(body(client.post(url,json=payload))["manual_records"])==1
    assert client.post(url,json=payload|{"minutes":15}).status_code==409
    with connect(client.app.state.database_path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE tasks SET total_goal=0 WHERE id=?", (task["id"],))
    record(client,day,task,"09:00:00","09:10:00","counted_label","counted_game")
    mid=body(client.get(f"/api/daily-execution/{day}"))["manual_records"][0]["id"]
    state=body(client.post(url,json={"day":day,"record_id":mid}))
    assert not state["tasks"][0]["completed"]
    assert state["task_execution_board"][0]["total_minutes"]==10


def test_disabled_override_and_idle_poll(client,monkeypatch):
    rid=create(client,"原规则","daily",remind_time="15:00")
    body(client.post("/api/routines",json={"id":rid,"once":True,"rule":{"title":"仅今天","schedule_type":"daily","remind_time":"15:00"}}))
    assert items(client)[rid]["title"]=="仅今天" and items(client,1)[rid]["title"]=="原规则"
    body(client.post("/api/routines",json={"id":rid,"rule":{"title":"原规则","schedule_type":"daily","enabled":False}}))
    assert rid not in items(client)
    from app.routers import deps
    monkeypatch.setattr(deps,"begin_immediate",lambda _:pytest.fail("空轮询不可取写锁"))
    client.app.state.ui_preview=True
    delivery.dispatch(client.app)



def test_revise_goals_preserves_records_and_rejects_stale_batch(client, monkeypatch):
    day = clock.today_iso()
    plan = plan_for(client, day)
    tasks = {t['category']: t for t in plan['tasks'] if not t['is_sub']}
    math, english = tasks['math'], tasks['english']
    segment = record(client, day, math, '08:00:00', '08:06:00')
    rid = create(client, '整理笔记')
    mark(client, rid)
    url = f'/api/daily-plans/{day}/goals'

    def revise(*changes, pid=plan['id']):
        return client.patch(url, json=dict(plan_id=pid, changes=list(changes)))

    update = dict(id=math['id'], previous=10, minutes=5)
    other = dict(id=english['id'], previous=0, minutes=35)
    assert revise(update, pid=plan['id']+1).status_code == 409
    new = body(revise(update))
    assert next(t for t in new['tasks'] if t['id'] == math['id'])['completed']
    before = dump(client)
    failed = revise(other, dict(update, minutes=25))
    assert failed.status_code == 409 and failed.json()['detail']['current'] == 5
    assert dump(client) == before
    body(revise(other))
    body(revise(dict(update, previous=5, minutes=0)))
    execution = body(client.get(f'/api/daily-execution/{day}'))
    assert execution['segments'][0]['id'] == segment['id']
    assert items(client)[rid]['status'] == 'done'
    advance(monkeypatch, 1)
    assert revise(update).status_code == 422


def test_initial_habit_migration_matches_independent_copies(tmp_path):
    import importlib.util
    from pathlib import Path
    import sqlite3

    path = Path(__file__).parents[1] / 'deploy' / 'verify-migration.py'
    spec = importlib.util.spec_from_file_location('migration_check', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source = tmp_path / 'old.db'
    with sqlite3.connect(source) as db:
        db.execute('CREATE TABLE old_history(id INTEGER PRIMARY KEY)')
        db.execute('INSERT INTO old_history VALUES(1)')
    validated = tmp_path / 'validated.db'
    module.verify(source, validated)
    initialize(source)
    assert module.snapshot(source) == module.snapshot(validated)


@pytest.mark.parametrize("mode", ["once_date", "daily"])
def test_reverse_skip_move_delete(client, mode):
    rid = create(client, "换睡衣", mode)
    path = f"/api/routines/{rid}/"
    skip = mark(client, rid, "skipped")
    assert items(client)[rid]["status"] == "skipped"
    body(client.post(path+"undo", json={"token":skip["undo"]}))
    assert items(client)[rid]["status"] == "pending"
    move = mark(client, rid, "pending", move=(clock.today_date()+timedelta(days=1)).isoformat()) if mode=="once_date" else mark(client,rid)
    removed = body(client.post(path+"delete",json={"title":"换睡衣"}))
    assert rid not in items(client,1)
    assert client.post(path+"undo",json={"token":move["undo"]}).status_code == 409
    body(client.post(path+"undo",json={"token":removed["undo"]}))
    assert rid in items(client,1)
    assert client.post(path+"undo",json={"token":removed["undo"]}).status_code == 409


def test_removed_habit_preserves_history(client,monkeypatch):
    rid = create(client, "拉伸", "daily", kind="habit")
    mark(client,rid)
    advance(monkeypatch,1)
    body(client.post(f"/api/routines/{rid}/delete",json={"title":"拉伸"}))
    assert items(client,-1)[rid]["status"] == "done"
    assert rid not in items(client)
    assert rid not in {x["id"] for x in body(client.get("/api/routines"))["rules"]}


def test_delete_linked_todo_never_closes_hub(client, monkeypatch):
    def forbidden(*args):
        pytest.fail("must not call Hub")
    monkeypatch.setattr(delivery, "hub", forbidden)
    rid = body(client.post("/api/routines",json={"hub_item_id":42,"rule":{"title":"取件"}}))["id"]
    path = f"/api/routines/{rid}/"
    removed = body(client.post(path+"delete",json={"title":"取件"}))
    assert rid not in items(client)
    body(client.post(path+"undo",json={"token":removed["undo"]}))
    assert items(client)[rid]["hub_item_id"] == 42


def test_undo_deferral_and_rest(client):
    habit = create(client, "运动", "daily", kind="habit")
    todo = create(client, "洗衣", "weekly", weekdays=[1])
    for rid, receipt in [(habit, mark(client, habit, "rest")),
                         (todo, mark(client, todo, "pending", move="2026-12-22"))]:
        body(client.post(f"/api/routines/{rid}/undo",json={"token":receipt["undo"]}))
        assert items(client)[rid]["status"] == "pending"
    assert todo not in items(client,1)


def test_mcp_once_partial_update_and_stale_preview(client):
    headers = {"Authorization": "Bearer test-only"}
    path = "/api/mcp/routines-bundle"
    rid = create(client, "旧标题", anchor_date="2026-12-22", detail="保留说明",
                 remind_time="19:00", push_title="日常提醒")
    payload = {"rules": [{"id": rid, "rule": {"title": "衣物归位"}}]}
    before = dump(client)
    change, = body(client.post(path, json=payload, headers=headers))["changes"]
    assert change["previous_title"] == "旧标题" and change["had_detail"]
    assert change["anchor_date"] == "2026-12-22" and change["remind_time"] == "19:00"
    assert dump(client) == before
    payload.update(dry_run=False, idempotency_key="once-edit", expected={str(rid):change["revision"]})
    result = body(client.post(path, json=payload, headers=headers))
    assert body(client.post(path, json=payload, headers=headers)) == result
    saved = items(client, 1)[rid]
    assert saved["title"] == "衣物归位" and saved["detail"] == "保留说明"
    assert saved["push_title"] == "日常提醒" and rid not in items(client)
    assert client.post(path,json=payload | {"idempotency_key":"stale"},headers=headers).status_code == 409
    patch = {"rules": [{"id":rid, "rule":{"detail":"新说明", "remind_time":None}}]}
    preview = body(client.post(path, json=patch, headers=headers))["changes"][0]
    patch.update(dry_run=False, idempotency_key="detail", expected={str(rid):preview["revision"]})
    body(client.post(path, json=patch, headers=headers))
    saved = items(client, 1)[rid]
    assert saved["title"] == "衣物归位" and saved["detail"] == "新说明" and saved["remind_time"] is None


def test_mcp_once_boundaries_and_completed_state(client, monkeypatch):
    headers = {"Authorization": "Bearer test-only"}
    path = "/api/mcp/routines-bundle"
    expired = create(client,"昨天")
    advance(monkeypatch,1)
    rid = create(client,"今天")
    mark(client,rid)
    linked = body(client.post("/api/routines",json={"hub_item_id":7,"rule":{"title":"取件"}}))["id"]
    for key, rule in [(expired,{"title":"覆盖"}),(linked,{"title":"覆盖"}),(rid,{"anchor_date":"2026-12-23"}),
                      (rid,{"kind":"habit","title":"转换"}),(rid,{"schedule_type":"daily","title":"转换"}),
                      (None,{"detail":"没有标题"})]:
        assert client.post(path,json={"rules":[{"id":key,"rule":rule}]},headers=headers).status_code == 422
    payload={"rules":[{"id":rid,"rule":{"title":"改名","detail":"执行步骤"}}]}
    change = body(client.post(path,json=payload,headers=headers))["changes"][0]
    payload.update(dry_run=False,idempotency_key="edit-done",expected={str(rid):change["revision"]})
    body(client.post(path,json=payload,headers=headers))
    assert items(client)[rid]["status"] == "done"
    snapshot = body(client.get("/api/mcp/day-snapshot?date="+clock.today_iso(),headers=headers))
    assert "执行步骤" not in str(snapshot)
    assert next(r for r in snapshot["routines"] if r["id"] == rid)["schedule_type"] == "once_date"


def test_manual_check_legacy_and_new_labels(client):
    day = clock.today_iso()
    task = plan_for(client,day)['tasks'][0]
    url = f"/api/tasks/{task['id']}/check"
    path = f'/api/daily-execution/{day}/segments'
    saved = body(client.post(url,json={'day':day,'start':'08:00','end':'09:00'}))['segments'][0]
    with connect(client.app.state.database_path) as db:
        db.execute('UPDATE task_execution_segments SET is_estimated=1,stop_reason=NULL WHERE id=?',(saved['id'],))
    data = {k:saved[k] for k in ('started_at','ended_at','task_id','segment_kind')}
    data['label_id'] = 'effective_math_course'
    changed = body(client.put(f"{path}/{saved['id']}",json=data))['segments'][0]
    assert changed['label_name']=='网课' and not changed['is_estimated']
    assert not body(client.delete(f"{path}/{saved['id']}"))['segments']
    record = body(client.post(url,json={'day':day,'minutes':120}))['manual_records'][0]
    revised = body(client.post(url,json={'day':day,'minutes':120,'record_id':record['id'],'label_id':'effective_math_course'}))
    assert revised['manual_records'][0]['label_name']=='网课'
    assert revised['time_summary']['categories']['learning']==7200
