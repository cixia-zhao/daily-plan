SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_date TEXT NOT NULL UNIQUE,
    energy TEXT NOT NULL,
    available_minutes INTEGER NOT NULL,
    day_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    methods_json TEXT NOT NULL DEFAULT '[]',
    safety_notice TEXT,
    degraded_reason TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    estimated_minutes INTEGER NOT NULL,
    actual_minutes INTEGER,
    priority INTEGER NOT NULL,
    completion_criteria TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'rule',
    position INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    completion_override INTEGER,
    total_goal INTEGER NOT NULL DEFAULT 0,
    task_type TEXT,
    habit_status TEXT,
    legacy_actual_minutes INTEGER,
    sub_category TEXT,
    is_sub INTEGER DEFAULT 0,
    hub_item_id INTEGER,
    hub_block_id INTEGER,
    hub_scheduled_date TEXT,
    hub_slot INTEGER,
    hub_bucket TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_plan_id ON tasks(plan_id);
CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_hub_item ON tasks(plan_id, hub_item_id)
    WHERE hub_item_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS hub_subject_preferences (
    hub_item_id INTEGER PRIMARY KEY,
    category TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hub_import_requests (
    request_id TEXT PRIMARY KEY NOT NULL,
    request_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS carryovers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    estimated_minutes INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    resolution TEXT,
    target_date TEXT,
    split_title TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS reviews (
    review_date TEXT PRIMARY KEY,
    distraction TEXT NOT NULL DEFAULT '',
    mood TEXT NOT NULL DEFAULT '',
    hardest_point TEXT NOT NULL DEFAULT '',
    effective_method TEXT NOT NULL,
    optimization_note TEXT NOT NULL DEFAULT '',
    real_progress TEXT NOT NULL DEFAULT '',
    tomorrow_focus TEXT NOT NULL,
    reflection_text TEXT NOT NULL DEFAULT '',
    learning_outcome TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS weekly_reports (
    end_date TEXT PRIMARY KEY,
    start_date TEXT NOT NULL,
    snapshot_json TEXT NOT NULL DEFAULT '{}',
    snapshot_hash TEXT NOT NULL DEFAULT '',
    deepseek_analysis_json TEXT,
    chatgpt_prompt_text TEXT NOT NULL DEFAULT '',
    final_report_text TEXT NOT NULL DEFAULT '',
    ai_status TEXT NOT NULL DEFAULT 'idle',
    ai_error TEXT,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS gpt_collab_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    record_type TEXT NOT NULL,
    anchor_key TEXT NOT NULL,
    date_label TEXT NOT NULL DEFAULT '',
    prompt_text TEXT NOT NULL DEFAULT '',
    response_text TEXT NOT NULL DEFAULT '',
    adopted_text TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(record_type, anchor_key)
);
CREATE TABLE IF NOT EXISTS task_execution_segments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_date TEXT NOT NULL,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    segment_kind TEXT NOT NULL,
    time_category TEXT,
    label_id TEXT,
    label_name TEXT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    included INTEGER NOT NULL DEFAULT 1,
    is_estimated INTEGER NOT NULL DEFAULT 0,
    auto_stop_at TEXT,
    stopped_automatically INTEGER NOT NULL DEFAULT 0,
    focus_group_id TEXT,
    stop_reason TEXT,
    pause_resolved_at TEXT,
    timer_check_reason TEXT,
    timer_check_resolved_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_execution_segments_plan_date ON task_execution_segments(plan_date);
CREATE INDEX IF NOT EXISTS idx_execution_segments_task_id ON task_execution_segments(task_id);
CREATE INDEX IF NOT EXISTS idx_execution_segments_time_window ON task_execution_segments(started_at, ended_at);
CREATE INDEX IF NOT EXISTS idx_execution_segments_active ON task_execution_segments(plan_date, started_at) WHERE ended_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_segments_focus_group ON task_execution_segments(plan_date, focus_group_id);
CREATE INDEX IF NOT EXISTS idx_segments_timer_check ON task_execution_segments(id)
    WHERE timer_check_reason IS NOT NULL AND timer_check_resolved_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ux_segments_unresolved_pause ON task_execution_segments(plan_date)
    WHERE stop_reason = 'paused' AND pause_resolved_at IS NULL;
CREATE TABLE IF NOT EXISTS execution_quick_corrections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_date TEXT NOT NULL,
    request_id TEXT NOT NULL UNIQUE,
    source_segment_id INTEGER NOT NULL REFERENCES task_execution_segments(id) ON DELETE CASCADE,
    correction_segment_id INTEGER NOT NULL UNIQUE REFERENCES task_execution_segments(id) ON DELETE CASCADE,
    continuation_segment_id INTEGER NOT NULL REFERENCES task_execution_segments(id) ON DELETE CASCADE,
    minutes INTEGER NOT NULL,
    time_category TEXT NOT NULL,
    created_at TEXT NOT NULL,
    request_json TEXT,
    original_state_json TEXT
);
CREATE TABLE IF NOT EXISTS task_duration_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    minutes INTEGER NOT NULL CHECK(minutes > 0 AND minutes <= 1440),
    label_id TEXT NOT NULL DEFAULT 'effective_english_words',
    label_name TEXT NOT NULL DEFAULT '背单词',
    source TEXT NOT NULL DEFAULT '墨墨',
    included INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_duration_records_task_id ON task_duration_records(task_id);
CREATE TABLE IF NOT EXISTS vocabulary_daily_counts (
    plan_date TEXT PRIMARY KEY,
    new_words INTEGER NOT NULL CHECK(new_words >= 0 AND new_words <= 10000),
    review_words INTEGER NOT NULL CHECK(review_words >= 0 AND review_words <= 10000),
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- Keep receipts after task deletion so retries cannot recreate deleted projects.
CREATE TABLE IF NOT EXISTS route_project_requests (
    request_id TEXT PRIMARY KEY NOT NULL,
    plan_date TEXT NOT NULL,
    request_json TEXT NOT NULL,
    task_id INTEGER NOT NULL,
    category TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS execution_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id INTEGER NOT NULL UNIQUE REFERENCES task_execution_segments(id) ON DELETE CASCADE,
    due_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    sent_at TEXT,
    error TEXT,
    claimed_at TEXT,
    kind TEXT NOT NULL DEFAULT 'activity'
);
CREATE INDEX IF NOT EXISTS idx_reminders_due ON execution_reminders(status, due_at);
CREATE TABLE IF NOT EXISTS daily_reset_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    restored_at TEXT
);
"""

SCHEMA += """
CREATE TABLE IF NOT EXISTS routine_rules(
 id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 hub_item_id INTEGER, hub_bucket TEXT, hub_origin_title TEXT,
 sync TEXT, sync_at TEXT, handoff_key TEXT UNIQUE, action TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS routine_hub_day ON routine_rules(substr(created_at,1,10),hub_item_id)
 WHERE hub_item_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS routine_versions(
 rule_id INTEGER NOT NULL REFERENCES routine_rules(id), since TEXT NOT NULL,
 spec TEXT NOT NULL, PRIMARY KEY(rule_id,since)
);
CREATE TABLE IF NOT EXISTS routine_days(
 rule_id INTEGER NOT NULL REFERENCES routine_rules(id), day TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending', completed_at TEXT, override TEXT, moved_to TEXT,
 PRIMARY KEY(rule_id,day)
);
CREATE INDEX IF NOT EXISTS routine_days_date ON routine_days(day);
CREATE TABLE IF NOT EXISTS routine_delivery(
 rule_id INTEGER NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL, claimed_at TEXT NOT NULL,
 PRIMARY KEY(rule_id,day)
);
CREATE TABLE IF NOT EXISTS routine_batches(
 key TEXT PRIMARY KEY, payload TEXT NOT NULL, result TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS routine_receipts(
 request_id TEXT PRIMARY KEY, operation TEXT NOT NULL, result_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS routine_hub_state(
 rule_id INTEGER PRIMARY KEY REFERENCES routine_rules(id), title TEXT NOT NULL,
 remote_version TEXT, can_reopen INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS routine_options(
 name TEXT PRIMARY KEY, value TEXT NOT NULL
);
"""
