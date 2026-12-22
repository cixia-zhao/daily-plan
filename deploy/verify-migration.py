#!/usr/bin/env python3
"""只迁移备份副本，校验全部原字段／记录保持；不改源库。"""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.database import initialize
from app.services import clock
from app.services.routines import Rule


def snapshot(path):
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        result = {}
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
            columns = [r[1] for r in db.execute(f'PRAGMA table_info("{table}")')]
            rows = db.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            result[table] = (columns, rows)
        return result


def verify(source, target):
    source, target = Path(source).resolve(), Path(target).resolve()
    if source == target or target.exists():
        raise ValueError('副本必须是不存在的新路径，不能覆盖源库或已有文件')
    target.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(f'file:{source}?mode=ro', uri=True) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    before = snapshot(target)
    seeded = {'routine_rules','routine_versions','routine_options'} if 'routine_options' not in before else set()
    first_pass = None
    for _ in range(2):
        initialize(target)
        migrated = snapshot(target)
        if first_pass is None:
            first_pass = migrated
        else:
            assert migrated == first_pass, '第二次迁移改变了表结构或记录'
        with sqlite3.connect(target) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            assert db.execute('PRAGMA foreign_key_check').fetchall() == []
            for table, (columns, rows) in before.items():
                names = ','.join(f'"{column}"' for column in columns)
                assert db.execute(f'SELECT {names} FROM "{table}" ORDER BY rowid').fetchall() == rows, f'{table}原记录变化'
            if seeded:
                day = clock.today_iso()
                assert db.execute('SELECT * FROM routine_options').fetchall() == [('start',day)]
                assert db.execute('SELECT count(*) FROM routine_rules').fetchone()[0] == 2
                assert db.execute('SELECT count(*) FROM routine_versions').fetchone()[0] == 2
                for key,title in [('rehab','运动'),('sleep','睡眠')]:
                    row = db.execute('''SELECT v.since,v.spec FROM routine_rules r
                        JOIN routine_versions v ON r.id=v.rule_id
                        WHERE r.handoff_key=? AND r.hub_item_id IS NULL AND r.sync IS NULL''',
                        (f'initial-{key}-{day}',)).fetchone()
                    assert row and row[0]==day and Rule.model_validate_json(row[1])==Rule(
                        title=title,kind='habit',schedule_type='daily',anchor_date=day)
            if 'total_goal' not in before.get('tasks', ([], []))[0]:
                assert db.execute('SELECT count(*) FROM tasks WHERE total_goal!=0').fetchone()[0]==0
            for table in set(migrated) - set(before) - seeded:
                assert db.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0] == 0, f'{table}新增表不为空'
            if 'is_estimated' not in before.get('task_execution_segments', ([], []))[0]:
                assert db.execute('SELECT COUNT(*) FROM task_execution_segments WHERE is_estimated!=0').fetchone()[0] == 0
            indexes = {row[1]: (row[2], row[4]) for row in db.execute('PRAGMA index_list(task_execution_segments)')}
            assert indexes['idx_segments_focus_group'] == (0, 0)
            assert indexes['ux_segments_unresolved_pause'] == (1, 1)
    with sqlite3.connect(target) as db:
        old_columns=before.get('task_execution_segments', ([], []))[0]
        if 'auto_stop_at' not in old_columns:
            assert db.execute('SELECT COUNT(*) FROM task_execution_segments WHERE auto_stop_at IS NOT NULL').fetchone()[0] == 0
        if 'stopped_automatically' not in old_columns:
            assert db.execute('SELECT COUNT(*) FROM task_execution_segments WHERE stopped_automatically!=0').fetchone()[0] == 0
        for column in ('focus_group_id', 'stop_reason', 'pause_resolved_at'):
            if column not in old_columns:
                assert db.execute(f'SELECT COUNT(*) FROM task_execution_segments WHERE "{column}" IS NOT NULL').fetchone()[0] == 0
    return {'source': str(source), 'validated_copy': str(target), 'migration_runs': 2,
            'old_tables': {table: len(rows) for table, (_, rows) in before.items()},
            'original_data_sha256': hashlib.sha256(repr(before).encode()).hexdigest(),
            'integrity': 'ok', 'foreign_keys': 'ok', 'old_values_unchanged': True}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source')
    parser.add_argument('copy')
    args = parser.parse_args()
    print(json.dumps(verify(args.source, args.copy), ensure_ascii=False))
