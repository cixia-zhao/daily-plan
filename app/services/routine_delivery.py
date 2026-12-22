"""后台仅在到期时获取写锁，领取后关闭连接，再调用外部服务。"""
import asyncio
import logging
import os
from datetime import timedelta
from urllib.parse import urlsplit

import httpx

from app.database import connect
from . import clock, routines

log = logging.getLogger(__name__)


def hub(app, method, path, payload=None):
    if getattr(app.state, "ui_preview", False):
        if path.startswith("/api/due-reminders"):
            return {"due_check_items":[]}
        if method == "GET":
            return {"item":{"status":"completed" if getattr(app.state, "preview_reopen", False) else "active","bucket":"A"}}
        if "plan-bundle" in path:
            return {"parent_id": -int(payload["idempotency_key"][-10:], 16)}
        return {"item":{"status":"completed" if path.endswith("complete") else "active"}}
    base = os.getenv("PLAN_HUB_API_BASE","").rstrip("/")
    token = os.getenv("PLAN_HUB_INTERNAL_TOKEN","").strip()
    url = urlsplit(base)
    if not app.state.routine_external or not token or url.hostname not in ("127.0.0.1","::1","localhost") or url.scheme not in ("http","https") or url.username or url.query or url.fragment:
        raise RuntimeError("Hub 未启用")
    with httpx.Client(timeout=3.5,trust_env=False,follow_redirects=False) as client:
        result = client.request(method,base+path,json=payload,headers={"Authorization":"Bearer "+token})
        result.raise_for_status()
        return result.json()


def sync(app, rid, transfer=False):
    path = app.state.database_path
    from app.routers.deps import begin_immediate
    with connect(path) as db:
        begin_immediate(db)
        row = db.execute("SELECT * FROM routine_rules WHERE id=?", (rid,)).fetchone()
        if not row:
            return
        if transfer and row["sync"] is not None:
            return
        action = "transfer" if transfer else row["action"]
        if not action or (not transfer and row["sync"] not in ("pending","failed")):
            return
        if action == "transfer":
            item = routines.lookup(db,rid,clock.today_date(),all_rules=True)
            if not transferable(db,item):
                return
        db.execute("UPDATE routine_rules SET sync='sending',action=?,sync_at=? WHERE id=?",
                   (action,clock.now_iso(),rid))
        hub_id = row["hub_item_id"]
        receipt = db.execute("SELECT * FROM routine_hub_state WHERE rule_id=?",(rid,)).fetchone()
    revision = None
    owned = False
    try:
        if action == "transfer":
            payload = {"parent":{"title":item["title"],"bucket":"A"},"dry_run":False,
                       "idempotency_key":"daily-plan-"+row["handoff_key"]}
            hub_id = int(hub(app,"POST","/api/mcp/plan-bundle",payload)["parent_id"])
            if not getattr(app.state,"ui_preview",False) and not 0<hub_id<2**63:
                hub_id = None
                raise ValueError("Hub 回执无效")
            state = "transferred"
        else:
            target = "/api/items/"+str(hub_id)
            desired = "completed" if action=="complete" else "active"
            if getattr(app.state,"ui_preview",False):
                current = {"bucket":"A","status":"active" if action=="complete" else "completed"}
            else:
                data = hub(app,"GET",target)
                current = data.get("item",data)
            if current["bucket"]!="A" or current["status"] not in ("active","completed"):
                raise ValueError("Hub 状态已变更")
            preview = getattr(app.state,"ui_preview",False)
            if not preview and (not receipt or current.get("id")!=hub_id or current.get("title")!=receipt["title"]):
                raise ValueError("Hub 事项已变更")
            revision = current.get("updated_at")
            if current["status"]!=desired:
                if not preview and receipt["remote_version"] and receipt["remote_version"]!=revision:
                    raise ValueError("Hub 已另行更新")
                if action=="reopen" and not preview and not receipt["can_reopen"] and current.get("close_note")!="已在今日航线完成":
                    raise ValueError("无法确认原完结来源")
                payload = {"close_note":"已在今日航线完成"} if action=="complete" else {}
                result = hub(app,"POST",target+"/"+action,payload)["item"]
                if result["status"]!=desired:
                    raise ValueError("Hub 未确认")
                revision = result.get("updated_at")
                owned = action=="complete"
            elif action=="complete":
                owned = current.get("close_note")=="已在今日航线完成"
            state = "synced"
    except (httpx.HTTPError,RuntimeError,ValueError,KeyError,TypeError,OSError,OverflowError,AttributeError):
        state = "failed"
    with connect(path) as db:
        begin_immediate(db)
        if state=="synced":
            db.execute("UPDATE routine_hub_state SET remote_version=?,can_reopen=? WHERE rule_id=?",
                       (revision,owned,rid))
        db.execute("""UPDATE routine_rules SET sync=?,hub_item_id=?,sync_at=?,
                     hub_bucket=CASE WHEN ? IS NOT NULL THEN 'A' ELSE hub_bucket END
                     WHERE id=? AND sync='sending'""",(state,hub_id,clock.now_iso(),hub_id,rid))


def transferable(db,item):
    if item["hub_item_id"] or item["kind"]!="todo" or item["schedule_type"]!="once_date":
        return False
    if not item["enabled"] or item["anchor_date"] >= clock.today_iso():
        return False
    status = db.execute("SELECT status FROM routine_days WHERE rule_id=? AND day=?",
                        (item["id"],item["anchor_date"])).fetchone()
    return not status or status[0]=="pending"


def options(db):
    row = db.execute("SELECT value FROM routine_options WHERE name='hub_time'").fetchone()
    return row[0] if row else ""


def ready(item,day):
    if item["status"]!="pending" or not item["remind_time"]:
        return False
    if item["schedule_type"]=="weekly_goal":
        left = item["weekly_goal"]-item["week_count"]
        return left>0 and (not item["smart"] or 7-day.weekday() <= left)
    return True


def dispatch(app):
    from app.routers.deps import begin_immediate
    now = clock.now_local()
    day = now.date()
    iso = day.isoformat()
    stamp = clock.local_iso(now)
    stale = clock.local_iso(now-timedelta(minutes=2))
    path = app.state.database_path
    preview = getattr(app.state,"ui_preview",False)
    sender = app.state.reminder_sender
    with connect(path) as db:
        calendar = routines.Calendar(db,day,daily=True)
        due = [x for x in calendar.project(day) if ready(x,day)]
        transfers = [r[0] for r in db.execute("""
            SELECT r.id FROM routine_rules r JOIN routine_versions v ON v.rule_id=r.id
            WHERE r.sync IS NULL AND r.hub_item_id IS NULL
              AND v.since=(SELECT MAX(since) FROM routine_versions WHERE rule_id=r.id AND since<=?)
              AND json_extract(v.spec,'$.enabled')=1 AND json_extract(v.spec,'$.kind')='todo'
              AND json_extract(v.spec,'$.schedule_type')='once_date'
              AND json_extract(v.spec,'$.anchor_date')<?
              AND NOT EXISTS(SELECT 1 FROM routine_days WHERE rule_id=r.id
                             AND day=json_extract(v.spec,'$.anchor_date') AND status!='pending')
            LIMIT 20""",(iso,iso))]
        pending = [r["id"] for r in calendar.rules.values() if r["sync"]=="pending"]
        summary = options(db)
        if summary:
            due.append({"id":0,"remind_time":summary})
        sent = {r[0] for r in db.execute("SELECT rule_id FROM routine_delivery WHERE day=?",(iso,))}
        recover = db.execute("""SELECT 1 FROM routine_rules WHERE sync='sending' AND sync_at<?
                       UNION ALL SELECT 1 FROM routine_delivery WHERE status='sending' AND claimed_at<? LIMIT 1""",
                       (stale,stale)).fetchone()
    if recover:
        with connect(path) as db:
            begin_immediate(db)
            db.execute("UPDATE routine_rules SET sync='failed' WHERE sync='sending' AND sync_at<?",(stale,))
            db.execute("UPDATE routine_delivery SET status='failed' WHERE status='sending' AND claimed_at<?",(stale,))
    for item in due:
        rid = item["id"]
        due_time = iso+"T"+item["remind_time"]+":00"
        if rid in sent or stamp < due_time or not (preview or getattr(sender,"channel",None)=="pushplus"):
            continue
        with connect(path) as db:
            begin_immediate(db)
            if rid:
                live = next((x for x in routines.Calendar(db,day,daily=True).project(day) if x["id"]==rid),None)
                if not live or not ready(live,day) or live["remind_time"]!=item["remind_time"]:
                    continue
                item = live
            elif options(db)!=summary:
                continue
            if not db.execute("INSERT OR IGNORE INTO routine_delivery VALUES(?,?,'sending',?)",(rid,iso,stamp)).rowcount:
                continue
        state = "expired"
        if clock.today_iso()==iso and clock.seconds_between(due_time,clock.now_iso()) <= 600:
            try:
                if rid:
                    title = item["push_title"] or "例行提醒时间到了"
                    link = "/?routine="+str(rid)
                else:
                    count = len(hub(app,"GET","/api/due-reminders?date="+iso)["due_check_items"])
                    title = f"Hub 有 {count} 项到期再确认" if count else ""
                    link = os.getenv("PLAN_HUB_PUBLIC_URL","")
                    if title and not preview and (not link.startswith("https://") or not urlsplit(link).hostname):
                        raise ValueError("缺少公开地址")
                if title and not preview:
                    sender.send(title,link=link)
                state = ("simulated" if preview else "sent") if title else "empty"
            except Exception as exc:
                log.warning("例行提醒未确认 (%s)",type(exc).__name__)
                state = "failed"
        with connect(path) as db:
            begin_immediate(db)
            db.execute("UPDATE routine_delivery SET status=? WHERE day=? AND rule_id=?",(state,iso,rid))
    for rid in pending:
        sync(app,rid)
    for rid in transfers:
        sync(app,rid,True)


async def worker(app):
    while True:
        try:
            await asyncio.to_thread(dispatch,app)
        except Exception as exc:
            log.warning("清单调度异常 (%s)",type(exc).__name__)
        await asyncio.sleep(15)
