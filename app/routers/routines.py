from collections import Counter
from uuid import UUID
from datetime import date, timedelta
import json
from hashlib import sha256
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Query
from pydantic import BaseModel, ConfigDict, Field

from app.database import connect
from app.services import routine_undo, clock, execution_engine as engine, routines as rules, routine_delivery as delivery
from app.services.settings_store import get_settings
from app.services.review_engine import serialize_daily_review, serialize_daily_reviews_range
from .deps import begin_immediate, db_session, replay

router = APIRouter(prefix="/api")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Save(Input):
    request_id: UUID | None = None
    rule: rules.Rule
    id: int | None = Field(None,gt=0)
    once: bool = False
    hub_item_id: int | None = Field(None,gt=0,le=2**63-1)
    hub_origin_title: str | None = Field(None,max_length=200)


class Mark(Input):
    status: Literal["pending","done","skipped","rest"]
    day: date
    move: date | None = None
    reopen: bool = False


class Options(Input):
    hub_time: str = Field(pattern=r"^(?:|(?:[01]\d|2[0-3]):[0-5]\d)$")


@router.get("/routines")
def read(request: Request, day: date | None = None):
    day = day or clock.today_date()
    with db_session(request) as db:
        cal = rules.Calendar(db,day,daily=True)
        delivered = {r["rule_id"]:r["status"] for r in db.execute("SELECT * FROM routine_delivery WHERE day=?", (day.isoformat(),))}
        items = cal.project(day)
        active = cal.project(day, all_rules=True)
        recent = {}
        for row in db.execute("""SELECT rule_id,day,status FROM routine_days
                                 WHERE day BETWEEN ? AND ?""",
                              (date.fromordinal(max(1,day.toordinal()-6)).isoformat(), day.isoformat())):
            recent.setdefault(row["rule_id"], {})[row["day"]] = row["status"]
        last = dict(db.execute("""SELECT rule_id,max(day) FROM routine_days
                                  WHERE status='done' AND day<=? GROUP BY rule_id""", (day.isoformat(),)))
        for item in items + active:
            item["recent"] = recent.get(item["id"], {})
            item["last_completed"] = last.get(item["id"])
            item["delivery"] = delivered.get(item["id"])
        return {"date":day, "items":items,"counts":rules.counts(items),
                "rules":[x for x in active if x["schedule_type"]!="once_date" or x["anchor_date"]>=day.isoformat()],
                "failed":[x for x in active if x["sync"]=="failed"],
                "hub_time":delivery.options(db),
                "legacy":[dict(r) for r in db.execute("""SELECT c.id,c.title,c.estimated_minutes,p.plan_date,c.category
                       FROM carryovers c JOIN tasks t ON t.id=c.task_id JOIN plans p ON p.id=t.plan_id
                       WHERE c.status='pending' AND t.hub_item_id IS NULL AND t.completed=0""")]}


@router.post("/routines")
def save(payload: Save, request: Request):
    with db_session(request) as db:
        begin_immediate(db)
        previous = replay(db,payload,"save")
        if previous:
            return {"id":previous}
        if payload.id:
            before = routine_undo.snapshot(db, payload.id)
            rules.update(db,payload.id,payload.rule,clock.today_date(),payload.once)
            replay(db,payload,"save",payload.id)
            return {"id":payload.id, **routine_undo.remember(db, payload.id, before)}
        if payload.hub_item_id and (payload.rule.kind!="todo" or payload.rule.schedule_type!="once_date"
                                    or payload.rule.anchor_date!=clock.today_date()):
            raise HTTPException(422,"仅支持加入今天的一次性待办")
        rid = rules.create(db,payload.rule,hub=payload.hub_item_id,origin=payload.hub_origin_title)
        replay(db,payload,"save",rid)
        return {"id":rid}


@router.post("/routines/options")
def configure(payload: Options, request: Request):
    with db_session(request) as db:
        begin_immediate(db)
        db.execute("INSERT OR REPLACE INTO routine_options VALUES('hub_time',?)",(payload.hub_time,))
    return payload


@router.post("/routines/legacy/{cid}")
def migrate(cid: int, request: Request):
    with db_session(request) as db:
        begin_immediate(db)
        row = db.execute("""SELECT c.* FROM carryovers c JOIN tasks t ON t.id=c.task_id
                            WHERE c.id=? AND c.status='pending' AND t.completed=0 AND t.hub_item_id IS NULL""",(cid,)).fetchone()
        if not row:
            raise HTTPException(409,"此项已处理")
        rid = rules.create(db,rules.Rule(title=row["title"]))
        db.execute("UPDATE carryovers SET status='consumed',resolution='light' WHERE id=?",(cid,))
        return {"id":rid}


@router.post("/routines/{rid}/check")
def mark(rid: int, payload: Mark, request: Request):
    with db_session(request) as db:
        begin_immediate(db)
        before = routine_undo.snapshot(db, rid)
        sync = rules.checkin(db,rid,payload.day,payload.status,move=payload.move,reopen=payload.reopen)
        undo = {} if sync else routine_undo.remember(db, rid, before)
    if sync:
        delivery.sync(request.app,rid)
    return {"saved":True, **undo}


class Remove(Input):
    title: str = Field(min_length=1, max_length=200)


class Undo(Input):
    token: str = Field(min_length=32, max_length=32)


@router.post("/routines/{rid}/delete")
def remove(rid: int, payload: Remove, request: Request):
    with db_session(request) as db:
        begin_immediate(db)
        before = routine_undo.snapshot(db, rid)
        routine_undo.remove(db, rid, payload.title)
        return routine_undo.remember(db, rid, before)


@router.post("/routines/{rid}/undo")
def undo_change(rid: int, payload: Undo, request: Request):
    with db_session(request) as db:
        begin_immediate(db)
        routine_undo.restore(db, rid, payload.token)
    return {"saved":True}


@router.post("/routines/{rid}/retry")
def retry(rid: int, request: Request):
    delivery.sync(request.app,rid)
    return {"saved":True}


class Correction(Input):
    label_id: str | None = Field(None,max_length=100)
    request_id: UUID | None = None
    day: date
    completed: bool | None = None
    minutes: int | None = Field(None,ge=1,le=1440)
    start: str | None = Field(None,pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    end: str | None = Field(None,pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    record_id: int | None = None


@router.post("/tasks/{task_id}/check")
def correct(task_id:int, payload:Correction, request:Request):
    day = payload.day.isoformat()
    if day != clock.today_iso():
        raise HTTPException(422,"只能核对今天的航线")
    with db_session(request) as db:
        begin_immediate(db)
        task = engine.get_task_row_for_execution(db,day,task_id)
        operation = f"check/{task_id}"
        if replay(db,payload,operation):
            return engine.build_execution_payload(db,day)
        engine.prepare_execution_task(db,task)
        label_id, label_name, included = "manual_duration", "补记", 1
        if payload.record_id:
            prior = db.execute("SELECT * FROM task_duration_records WHERE task_id=? AND id=? AND source='check'",
                               (task_id,payload.record_id)).fetchone()
            if prior:
                label_id, label_name, included = prior["label_id"], prior["label_name"], prior["included"]
            if not db.execute("DELETE FROM task_duration_records WHERE task_id=? AND id=? AND source='check'",
                              (task_id,payload.record_id)).rowcount:
                raise HTTPException(409,"补记已更改，请刷新")
        if "label_id" in payload.model_fields_set and payload.label_id != label_id:
            if payload.label_id:
                label_id, label_name = engine.resolve_segment_label(get_settings(db), task["category"], payload.label_id, "effective")
                engine.handle_word_segment_conflict(db,day,task["category"],label_id,"effective",None)
            else:
                label_id, label_name = "manual_duration", "补记"
            included = 1
        if payload.start or payload.end:
            if not payload.start or not payload.end:
                raise HTTPException(422,"请填写完整的起止时间")
            start,end = (day+"T"+v+":00" for v in (payload.start,payload.end))
            if not start<end<=clock.now_iso() or (payload.minutes and clock.seconds_between(start,end)!=payload.minutes*60):
                raise HTTPException(422,"请核对起止时间和分钟，不能补记未来时间")
            engine.assert_no_segment_overlap(db,day,task_id,start,end)
            db.execute("""INSERT INTO task_execution_segments(plan_date,task_id,segment_kind,time_category,
                          label_id,label_name,started_at,ended_at,stop_reason,included) VALUES(?,?,'effective','learning',?,?,?,?,'manual',?)""",
                       (day,task_id,None if label_id == "manual_duration" else label_id,label_name,start,end,included))
        elif payload.minutes:
            db.execute("""INSERT INTO task_duration_records(task_id,minutes,label_id,label_name,source,included)
                          VALUES(?,?,?,?,'check',?)""",(task_id,payload.minutes,label_id,label_name,included))
        db.execute("""UPDATE tasks SET completion_override=?,completed=coalesce(?,completed) WHERE id=?""",
                   (payload.completed,payload.completed,task_id))
        replay(db,payload,operation,task_id)
        engine.sync_plan_tasks_to_db(db,task["plan_id"])
        return engine.build_execution_payload(db,day)


class BundleRule(rules.Rule):
    # Only existing once_date todos may omit title.
    title: str | None = Field(None, min_length=1, max_length=200)


class BundleSave(Save):
    rule: BundleRule


class Bundle(Input):
    dry_run: bool = True
    idempotency_key: str | None = Field(None,min_length=1,max_length=128)
    expected: dict[int, str] = Field(default_factory=dict, max_length=100)
    rules: list[BundleSave] = Field(default_factory=list,max_length=100)
    todos: list[str] = Field(default_factory=list,max_length=100)
    enabled: dict[int,bool] = Field(default_factory=dict,max_length=100)


def edit_once(db, rid, today, old, rule, body):
    if (old["kind"], old["schedule_type"], rule.kind, rule.schedule_type) != (
            "todo", "once_date", "todo", "once_date"):
        raise HTTPException(422, "不能在一次性待办和其他规则之间转换")
    if old["anchor_date"] < today.isoformat():
        raise HTTPException(422, "不能覆盖历史待办")
    fields = rule.model_dump(mode="json", exclude_unset=True)
    # Rule.check normalizes from_completion=False even when absent in the request.
    fields.pop("from_completion", None)
    allowed = {"kind", "schedule_type", "title", "detail", "anchor_date", "remind_time", "push_title", "enabled"}
    if fields.keys() - allowed or not fields.keys() - {"kind", "schedule_type"} or fields.get("title", "") is None:
        raise HTTPException(422, "请只填写一次性待办需要修改的字段")
    if db.execute("SELECT 1 FROM routine_days WHERE rule_id=? AND day=? AND override IS NOT NULL",
                  (rid, today.isoformat())).fetchone():
        raise HTTPException(409, "存在单日覆盖，请先在网页核对")
    current = {k:old[k] for k in rules.Rule.model_fields}
    updated = rules.Rule.model_validate(current | fields)
    if updated.anchor_date < today or (old["status"] != "pending" and updated.anchor_date.isoformat() != old["anchor_date"]):
        raise HTTPException(422, "不能改到过去或移动已处理的待办")
    # Recheck the preview under the commit lock, including omitted fields.
    revision = sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()
    if not body.dry_run and body.expected.get(rid) != revision:
        raise HTTPException(409, "待办已变化，请重新预演")
    changed = sorted(k for k, v in fields.items() if current[k] != v)
    return updated, {"changed_fields":changed, "revision":revision, "previous_title":old["title"], "status":old["status"],
                     "had_detail":bool(old["detail"]), "anchor_date":updated.anchor_date.isoformat(),
                     "remind_time":updated.remind_time, "push_title":updated.push_title}


@router.post("/mcp/routines-bundle")
def bundle(body: Bundle, request: Request):
    key = body.idempotency_key
    if not body.dry_run and (not key or not key.strip()):
        raise HTTPException(422,"实际写入需要幂等键")
    raw = json.dumps(body.model_dump(mode="json",exclude_unset=True),sort_keys=True)
    with connect(request.app.state.database_path) as db:
        if not body.dry_run:
            begin_immediate(db)
            row = db.execute("SELECT * FROM routine_batches WHERE key=?",(key,)).fetchone()
            if row:
                if row["payload"]!=raw:
                    raise HTTPException(409,"幂等键已用于其他请求")
                return json.loads(row["result"])
        today = clock.today_date()
        actions = list(body.rules)
        ids = [a.id for a in actions if a.id] + list(body.enabled)
        if len(ids) != len(set(ids)):
            raise HTTPException(422, "同批不得重复修改同一事项")
        for title in body.todos:
            if not title.strip() or len(title)>200:
                raise HTTPException(422,"待办名称应在 1 至 200 字之间")
            actions.append(Save(rule=rules.Rule(title=title)))
        for rid,enabled in body.enabled.items():
            old = rules.lookup(db,rid,today,all_rules=True)
            if old["schedule_type"] == "once_date":
                raise HTTPException(422, "暂停和恢复仅适用于周期规则")
            spec = rules.Rule(**{k:old[k] for k in rules.Rule.model_fields})
            actions.append(Save(id=rid,rule=spec.model_copy(update={"enabled":enabled})))
        output=[]
        for action in actions:
            rid=action.id
            if action.hub_item_id or action.once or action.request_id:
                raise HTTPException(422,"不支持代替 Hub 操作或单次覆盖")
            rule = action.rule
            change = {}
            if rid:
                old = rules.lookup(db, rid, today, all_rules=True)
                if old["hub_item_id"] or old["sync"] in ("sending", "transferred", "pending", "failed"):
                    raise HTTPException(422, "不支持修改 Hub 关联或同步中的事项")
                if old["schedule_type"] == "once_date" or rule.schedule_type == "once_date":
                    rule, change = edit_once(db, rid, today, old, rule, body)
            if not rule.title:
                raise HTTPException(422, "新建事项或更新周期规则需要标题")
            if not rid and rule.anchor_date < today:
                raise HTTPException(422, "不能创建过去事项")
            if not body.dry_run:
                if rid:
                    rules.update(db, rid, rule, today)
                else:
                    rid = rules.create(db, rule)
            output.append({"id":rid, "title":rule.title, "enabled":rule.enabled, **change})
        result={"dry_run":body.dry_run,"changes":output}
        if not body.dry_run:
            db.execute("INSERT INTO routine_batches VALUES(?,?,?)",(key,raw,json.dumps(result)))
        return result


def minutes(summary):
    return {k:v/60 for k,v in summary["categories"].items()}


@router.get("/mcp/day-snapshot")
def snapshot(request: Request, day: date=Query(alias="date")):
    with db_session(request) as db:
        data = serialize_daily_review(db,day.isoformat())
        rows = db.execute("""SELECT t.id,t.title,t.category,t.estimated_minutes,t.is_sub,t.hub_item_id
                             FROM tasks t JOIN plans p ON p.id=t.plan_id WHERE p.plan_date=?""",(day.isoformat(),))
        boards = {b["task_id"]:b for b in data["task_execution_board"]}
        items = data["routines"]
        return {"date":day,"status":data["status"],"review":data["review"],"routes":data["routes"],
                "minutes":minutes(data["time_summary"]),"effective_ratio":data["time_summary"]["effective_ratio"],
                "tasks":[dict(row,minutes=minutes(boards[row["id"]]["time_summary"]) if row["id"] in boards else {k:0 for k in data["time_summary"]["categories"]},
                              completed=bool(boards.get(row["id"],{}).get("completed"))) for row in rows],
                "routines":[{k:x[k] for k in ("id","title","kind","status","schedule_type","hub_item_id")} for x in items],
                "counts":rules.counts(items)}


@router.get("/mcp/day-timeline")
def timeline(request:Request, day: date=Query(alias="date")):
    with db_session(request) as db:
        return {"date":day,"records":engine.execution_records(db,day.isoformat())}


@router.get("/mcp/period-trends")
def trends(request:Request, start:date=Query(alias="start_date"), end:date=Query(alias="end_date")):
    if not 0 <= (end-start).days <= 365:
        raise HTTPException(422,"请选择 1 至 366 天")
    with db_session(request) as db:
        days = serialize_daily_reviews_range(db,start,end)
        categories = Counter()
        hours = Counter()
        daily=[]
        for data in days:
            for task in data["task_execution_board"]:
                categories[task["category"]] += task["effective_seconds"]
            daily.append({"date":data["date"],"minutes":minutes(data["time_summary"]),
                          "effective_ratio":data["time_summary"]["effective_ratio"],"counts":data["routine_counts"]})
        for s in db.execute("""SELECT s.*,t.title AS task_title FROM task_execution_segments s JOIN tasks t ON t.id=s.task_id WHERE included=1 AND plan_date BETWEEN ? AND ?
                             AND (time_category='distraction' OR (time_category IS NULL AND segment_kind='counted_label'))""",
                            (start.isoformat(),end.isoformat())):
            segment = engine.serialize_execution_segment_row(s)
            cursor = clock.parse_iso_datetime(s["started_at"]).astimezone(clock.APP_TIMEZONE)
            stop = cursor+timedelta(seconds=segment["seconds"])
            while cursor<stop:
                edge = min(stop,cursor.replace(minute=0,second=0,microsecond=0)+timedelta(hours=1))
                hours[cursor.hour] += (edge-cursor).total_seconds()/60
                cursor = edge
        summary = rules.summarize(rules.Calendar(db,end),start,min(end,clock.today_date()))
        for group in summary["groups"]:
            group["rate"]=group["done"]/group["total"] if group["total"] else None
        return {"days":daily,"category_share":{k:v/(sum(categories.values()) or 1) for k,v in categories.items()},
                "distraction_minutes_by_hour":dict(hours.most_common()),"routines":summary}
