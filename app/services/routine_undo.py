"""One guarded receipt per rule. Never rewind reminders or external activity."""
import json
from uuid import uuid4

from fastapi import HTTPException

from . import clock, routines


def snapshot(db, rid):
    day = clock.today_iso()
    rule = db.execute("SELECT * FROM routine_rules WHERE id=?", (rid,)).fetchone()
    if not rule:
        raise HTTPException(404, "事项已不存在")
    return {
        "rule": dict(rule),
        "versions": [list(row) for row in db.execute(
            "SELECT * FROM routine_versions WHERE rule_id=? AND since>=? ORDER BY since", (rid, day))],
        "days": [list(row) for row in db.execute(
            "SELECT * FROM routine_days WHERE rule_id=? AND day>=? ORDER BY day", (rid, day))],
    }


def remember(db, rid, before):
    after = snapshot(db, rid)
    if after == before:
        return {}
    now = clock.now_local().timestamp()
    db.execute("DELETE FROM routine_options WHERE name LIKE 'undo:%' AND json_extract(value,'$.expires')<?", (now,))
    token = uuid4().hex
    receipt = dict(token=token, expires=now+60, day=clock.today_iso(), before=before, after=after)
    db.execute("INSERT OR REPLACE INTO routine_options VALUES(?,?)", (f"undo:{rid}", json.dumps(receipt)))
    return {"undo": token}


def restore(db, rid, token):
    key = f"undo:{rid}"
    row = db.execute("SELECT value FROM routine_options WHERE name=?", (key,)).fetchone()
    saved = json.loads(row[0]) if row else {}
    day = clock.today_iso()
    if (saved.get("token") != token or saved["day"] != day or saved["expires"] < clock.now_local().timestamp()
            or snapshot(db, rid) != saved["after"]):
        raise HTTPException(409, "事项已变化或撤回已过期，请刷新查看")
    before = saved["before"]
    rule = before["rule"]
    if rule["hub_item_id"] and db.execute(
        "SELECT 1 FROM routine_rules WHERE hub_item_id=? AND id<>? AND substr(created_at,1,10)=?",
        (rule["hub_item_id"], rid, rule["created_at"][:10]),
    ).fetchone():
        raise HTTPException(409, "这项 Hub 事务已重新加入，无法重复恢复")
    for table, column, rows, slots in (
        ("routine_versions", "since", before["versions"], "?,?,?"),
        ("routine_days", "day", before["days"], "?,?,?,?,?,?"),
    ):
        db.execute(f"DELETE FROM {table} WHERE rule_id=? AND {column}>=?", (rid, day))
        db.executemany(f"INSERT INTO {table} VALUES({slots})", rows)
    db.execute("""UPDATE routine_rules SET updated_at=?,hub_item_id=?,sync=?,sync_at=?,action=? WHERE id=?""",
               (rule["updated_at"], rule["hub_item_id"], rule["sync"], rule["sync_at"], rule["action"], rid))
    db.execute("DELETE FROM routine_options WHERE name=?", (key,))


def remove(db, rid, expected):
    day = clock.today_date()
    item = routines.lookup(db, rid, day, all_rules=True)
    if item["title"] != expected:
        raise HTTPException(409, "规则已修改，请刷新后再删除")
    if item["sync"] in ("sending", "transferred", "pending", "failed"):
        raise HTTPException(409, "请先核对同步状态")
    # A dated tombstone hides the rule without destroying earlier check-ins.
    spec = {k: item[k] for k in routines.Rule.model_fields}
    spec.update(enabled=False, deleted=True)
    db.execute("INSERT OR REPLACE INTO routine_versions VALUES(?,?,?)", (rid, day.isoformat(), json.dumps(spec)))
    db.execute("UPDATE routine_rules SET updated_at=?,hub_item_id=NULL WHERE id=?", (clock.now_iso(), rid))
