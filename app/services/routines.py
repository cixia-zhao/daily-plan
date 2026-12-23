"""按生效日保存规则版本。日期投影只合并规则、例外及用户实际记录。"""
from collections import defaultdict
from datetime import date, timedelta
import json
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import clock

DAY = timedelta(days=1)


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200)
    kind: Literal["todo", "habit"] = "todo"
    detail: str = Field(default="", max_length=3000)
    push_title: str = Field(default="", max_length=48, pattern=r"^[^<>\r\n]*$")
    schedule_type: Literal["once_date", "daily", "weekly", "every_n_days", "weekly_goal"] = "once_date"
    anchor_date: date = Field(default_factory=clock.today_date)
    weekdays: list[int] = Field(default_factory=list, max_length=7)
    interval: int = Field(default=2, ge=1, le=3650)
    from_completion: bool = False
    weekly_goal: int = Field(default=3, ge=1, le=7)
    smart: bool = False
    remind_time: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    enabled: bool = True

    @model_validator(mode="after")
    def check(self):
        if self.schedule_type == "weekly" and (not self.weekdays or not set(self.weekdays) <= set(range(1, 8))):
            raise ValueError("请选择星期")
        if self.schedule_type == "weekly_goal" and self.kind != "habit":
            raise ValueError("每周自由次数仅适用于习惯")
        if self.schedule_type != "every_n_days":
            self.from_completion = False
        if self.anchor_date.year > 9998:
            raise ValueError("日期超出范围")
        return self


def create(db, spec, *, hub=None, origin=None, seed=None):
    # 两份迁移副本须生成完全相同的初始规则。默认习惯按启用日零点生效。
    now = spec.anchor_date.isoformat() + 'T00:00:00' if seed else clock.now_iso()
    handoff_key = f"initial-{seed}-{spec.anchor_date}" if seed else uuid4().hex
    if hub:
        for linked in Calendar(db,clock.today_date(),daily=True).project(clock.today_date()):
            if linked["hub_item_id"]==hub:
                return linked["id"]
        existing = db.execute("SELECT id FROM routine_rules WHERE hub_item_id=? AND substr(created_at,1,10)=?",
                              (hub, now[:10])).fetchone()
        if existing:
            return existing[0]
    if not seed and spec.anchor_date < clock.today_date():
        raise HTTPException(422, "新事项不能回填到过去")
    rid = db.execute("""INSERT INTO routine_rules(created_at,updated_at,hub_item_id,hub_bucket,hub_origin_title,handoff_key)
                       VALUES(?,?,?,?,?,?)""", (now, now, hub, "A" if hub else None, origin, handoff_key)).lastrowid
    if hub:
        db.execute("INSERT INTO routine_hub_state(rule_id,title) VALUES(?,?)",(rid,spec.title))
    db.execute("INSERT INTO routine_versions VALUES(?,?,?)", (rid, now[:10], spec.model_dump_json()))
    return rid


def initialize_rules(db):
    if db.execute("SELECT 1 FROM routine_options WHERE name='start'").fetchone():
        return
    start = clock.today_date()
    db.execute("INSERT INTO routine_options VALUES('start',?)", (start.isoformat(),))
    from .catalog import CATEGORY_DEFINITIONS
    for meta in CATEGORY_DEFINITIONS.values():
        if meta["default_task_type"] == "habit":
            create(db, Rule(title=meta["default_title"], kind="habit", schedule_type="daily", anchor_date=start), seed=meta["id"])


class Calendar:
    """一次加载区间内所有需要的行。历史完成日用于顺延和自然周次数。"""
    def __init__(self, db, end, *, daily=False):
        self.rules = {row["id"]: dict(row) for row in db.execute("SELECT * FROM routine_rules")}
        self.versions = defaultdict(list)
        self.days = defaultdict(dict)
        versions = "SELECT * FROM routine_versions WHERE since<=? ORDER BY since DESC"
        if daily:
            versions = """SELECT * FROM routine_versions v WHERE since=(
                SELECT max(since) FROM routine_versions newer WHERE newer.rule_id=v.rule_id AND since<=?)"""
        for row in db.execute(versions, (end.isoformat(),)):
            self.versions[row["rule_id"]].append((row["since"], json.loads(row["spec"])))
        history = "SELECT * FROM routine_days WHERE day<=? ORDER BY day"
        args = (end.isoformat(),)
        if daily:
            monday = (end-timedelta(days=end.weekday())).isoformat()
            history = """SELECT * FROM routine_days WHERE day BETWEEN ? AND ?
                UNION SELECT * FROM routine_days WHERE day<? AND moved_to>?
                UNION SELECT * FROM routine_days d WHERE day=(
                   SELECT max(day) FROM routine_days e WHERE e.rule_id=d.rule_id AND day<?
                   AND status IN ('done','skipped'))"""
            args = (monday,*args,monday,end.isoformat(),end.isoformat())
        for row in db.execute(history,args):
            self.days[row["rule_id"]][row["day"]] = dict(row)

    def project(self, day, *, all_rules=False):
        iso = day.isoformat()
        monday = (day - timedelta(days=day.weekday())).isoformat()
        result = []
        for rid, versions in self.versions.items():
            spec = next((s for since,s in versions if since <= iso), None)
            if not spec:
                continue
            if spec.get("deleted") and (all_rules or self.days[rid].get(iso, {}).get("status", "pending") == "pending"):
                continue
            records = self.days[rid]
            record = records.get(iso, {})
            rule = self.rules[rid]
            enabled = spec["enabled"]
            if not all_rules and enabled and record.get("override"):
                spec = json.loads(record["override"])
            anchor = date.fromisoformat(spec["anchor_date"])
            mode = spec["schedule_type"]
            delta = (day-anchor).days
            due = delta >= 0
            if mode == "once_date":
                due = delta == 0
            elif mode == "weekly":
                due = due and day.isoweekday() in spec["weekdays"]
            elif mode == "every_n_days":
                if spec["from_completion"]:
                    last = max((d for d, rec in records.items() if d < iso and rec["status"] in ("done","skipped")), default=None)
                    due = due and (not last or (day-date.fromisoformat(last)).days >= spec["interval"])
                    if any(d < iso < (rec["moved_to"] or "") for d,rec in records.items()):
                        due = False
                else:
                    due = due and delta % spec["interval"] == 0
            status = record.get("status", "pending")
            if not all_rules and status == "pending" and (not enabled or not spec["enabled"] or not (due or record.get("override"))):
                continue
            count = sum(1 for d, rec in records.items() if monday <= d <= iso and rec["status"] == "done")
            result.append(dict(spec, id=rid, status=status, completed_at=record.get("completed_at"),
                               moved_to=record.get("moved_to"), week_count=count,
                               hub_item_id=rule["hub_item_id"], hub_origin_title=rule["hub_origin_title"], hub_bucket=rule["hub_bucket"],
                               sync=rule["sync"], action=rule["action"]))
        return result


def lookup(db, rid, day, *, all_rules=False):
    item = next((r for r in Calendar(db, day).project(day, all_rules=all_rules) if r["id"] == rid), None)
    if not item:
        raise HTTPException(404, "找不到该事项")
    return item


def update(db, rid, spec, day, once=False):
    if day < clock.today_date():
        raise HTTPException(422, "不能覆盖历史规则")
    old = lookup(db, rid, day, all_rules=not once)
    if old["sync"] in ("sending","transferred","pending","failed"):
        raise HTTPException(409, "请先核对同步状态")
    if old["hub_item_id"] and (spec.kind != "todo" or spec.schedule_type != "once_date"):
        raise HTTPException(422, "Hub 直发事项仅支持一次性待办")
    if not once and spec.schedule_type=="once_date" and spec.anchor_date < day and spec.enabled:
        raise HTTPException(422,"请选择今天或以后的日期")
    if once:
        db.execute("""INSERT INTO routine_days(rule_id,day,override) VALUES(?,?,?)
                      ON CONFLICT(rule_id,day) DO UPDATE SET override=excluded.override""",
                   (rid,day.isoformat(),spec.model_dump_json()))
    else:
        db.execute("UPDATE routine_days SET override=NULL WHERE rule_id=? AND day=? AND status='pending'",(rid,day.isoformat()))
        db.execute("INSERT OR REPLACE INTO routine_versions VALUES(?,?,?)",
                   (rid,day.isoformat(),spec.model_dump_json()))
    db.execute("UPDATE routine_rules SET updated_at=? WHERE id=?", (clock.now_iso(),rid))


def checkin(db, rid, day, status, *, move=None, reopen=False):
    iso = day.isoformat()
    if day != clock.today_date():
        raise HTTPException(409, "仅可勾选今天的事项")
    item = lookup(db, rid, day)
    if item["sync"] in ("sending","pending"):
        raise HTTPException(409, "正在同步，请稍后重试")
    if move:
        if move.year>9998 or move <= day or item["kind"] != "todo" or item["status"] != "pending":
            raise HTTPException(422, "请选择以后的日期")
        spec = Rule(**{k:item[k] for k in Rule.model_fields})
        if spec.schedule_type == "once_date":
            spec.anchor_date = move
            update(db,rid,spec,day)
        else:
            if db.execute("SELECT 1 FROM routine_days WHERE rule_id=? AND day=?", (rid,move.isoformat())).fetchone() or (
                    not spec.from_completion and any(x["id"] == rid for x in Calendar(db,move).project(move))):
                raise HTTPException(409, "这一天已有同一事项")
            db.execute("INSERT INTO routine_days(rule_id,day,override) VALUES(?,?,?)",
                       (rid,move.isoformat(),spec.model_dump_json()))
        status = "deferred"
    elif status == item["status"]:
        return False
    if item["status"] == "deferred":
        raise HTTPException(409, "此事项已经延期")
    if status == "rest" and item["kind"] != "habit":
        raise HTTPException(422, "仅习惯可记录休息")
    now = clock.now_iso()
    db.execute("""INSERT INTO routine_days(rule_id,day,status,completed_at,moved_to) VALUES(?,?,?,?,?)
                  ON CONFLICT(rule_id,day) DO UPDATE SET status=excluded.status,
                  completed_at=excluded.completed_at,moved_to=excluded.moved_to""",
               (rid,iso,status,now if status=="done" else None,move.isoformat() if move else None))
    if not item["hub_item_id"]:
        return False
    action = "complete" if status=="done" else "reopen" if reopen and item["status"]=="done" else None
    db.execute("UPDATE routine_rules SET sync=?,action=?,sync_at=? WHERE id=?",
               ("pending" if action else "local",action,now,rid))
    return bool(action)


def counts(items):
    return {k: {"done":sum(x["status"]=="done" for x in items if x["kind"]==k),
                "total":sum(x["kind"]==k for x in items)}
            for k in ("todo","habit")}


def summarize(calendar, start, end):
    groups = {}
    totals = {"todo":{"done":0,"total":0},"habit":{"done":0,"total":0}}
    seen = set()
    for offset in range((end-start).days+1):
        day = start+offset*DAY
        for item in calendar.project(day):
            key = (item["id"],item["kind"])
            group = groups.setdefault(key,dict(id=item["id"],title=item["title"],kind=item["kind"],days={},done=0,total=0))
            group["days"][day.isoformat()] = item["status"]
            week = item["schedule_type"]=="weekly_goal"
            group["free"] = week
            bucket = (key,day-timedelta(days=day.weekday()))
            qty = (0 if bucket in seen else item["weekly_goal"]) if week else 1
            seen.add(bucket)
            group["total"] += qty
            group["done"] += int(item["status"]=="done")
            total = totals[item["kind"]]
            total["total"] += qty
            total["done"] += int(item["status"]=="done")
    return dict(counts=totals, groups=list(groups.values()))
