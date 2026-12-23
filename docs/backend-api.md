# 后端架构与 HTTP 接口参考

## 一、模块职责划分

| 模块路径 | 核心职责 |
| :--- | :--- |
| `app/main.py` | FastAPI 应用工厂、Argon2 会话认证、私有响应 `Cache-Control: no-store`、PWA 公开壳资源、`/return-today` 与 `/execute` 当日/历史分流 |
| `app/database.py` & `app/models.py` | SQLite 连接管理（`timeout=15.0`、`PRAGMA busy_timeout=5000`、rollback journal）与幂等列/索引迁移 |
| `app/routers/deps.py` | 数据库连接注入、`begin_immediate()` 写锁包装、仅写请求触发 `dispatch_auto_stops` |
| `app/routers/plans.py` | 今日草稿生成（外部 AI 请求脱离数据库锁）、草稿微调、确认批准、待审池处理、任务局部更新、月历状态与目标分钟历史建议 |
| `app/routers/execution.py` | 当日执行状态读取、有效计时启动/切换、分心与休息活动切换、停止计时、自动停止设定、时间段增删改、一键时间修正与快捷按钮管理、背单词词数与墨墨分钟录入 |
| `app/routers/reviews.py` | 单日复盘读写、周复盘导航与聚合看板、AI 周分析刷新、周最终稿与单日/单周 GPT 协作记录、按日重置快照与一键无损恢复 |
| `app/routers/settings.py` | 健康检查、移动端通知状态探测、全局设置与科目目录读写、有效细分标签 CRUD、在线一致 SQLite 数据库备份导出 |
| `app/routers/hub_bridge.py` | 获取 Hub 日程、解析来源、导入任务 |
| `app/routers/timer_checks.py` | 查询待核对记录，确认、修正或删除 |
| `app/services/timer_guard.py`、`auto_stop.py` | 连续有效学习门槛、自动停止、午夜结算 |
| `app/services/reminders.py`、`notification_channels.py` | 提醒队列、发送器选择与 [微信通知配置](pushplus.md) |
| `app/services/clock.py` | 统一 `Asia/Shanghai` 时区日期与 ISO 时间戳生成 |
| `app/services/catalog.py` | 统一内置 10 科与自定义 `custom_*` 科目的能力元数据、默认标签与快捷修正内置项 |
| `app/services/execution_engine.py` | 纯内存任务进度核算（保证 GET 100% 零写库）、写路径按需同步任务表、`±2 天` 安全窗口重叠检测、时间去向与学习有效率聚合 |
| `app/services/review_engine.py` | 单日与整周批量只读聚合、前一日与上周同期比较、`/return-today` 智能落点决策 |
| `app/services/settings_store.py` | 设置默认值合并、主项目配置、科目目录序列化（`category_catalog`）与快捷修正按钮持久化 |

---

## 二、核心数据不变量与并发契约

1. **只读请求零副作用**：所有 `GET` 端点在计算执行进度时仅使用内存聚合（`compute_task_progress`），已到期但尚未由后台结算的时间段也只在响应中投影为停止状态；`/return-today` 使用相同状态判定跳转。真实结算由后台调度与写请求完成。
2. **单活计时段约束**：任意时刻全库最多只允许存在一条 `ended_at IS NULL` 的运行中时间段；启动新任务或标签前会自动闭合上一段并取消其未发送提醒。
3. **重叠保护**：创建或修改时间段时，服务端在 `plan_date ± 2 天` 索引窗口及所有未闭合段上严格校验秒级区间不重叠（冲突返回 `409`）。
4. **学习有效率口径**：`effective_ratio = learning / (learning + distraction)`。主动休息（`rest`）、生活事务（`life`）与外部打断（`external`）单列统计，不计入有效率分母；未记录空白时段不推断为任何分类。
5. **幂等时间修正**：`POST /api/daily-execution/{plan_date}/time-corrections` 通过 `request_id` 保证网络重试幂等，并将修正前快照写入 `execution_quick_corrections.original_state_json`，删除生成的估计段即可精准还原原计时段。

---

## 三、主要 API 速查

### 1. 计划与旧待审记录
- `POST /api/daily-plans/draft`：生成或重生成指定日期草稿
- `GET /api/daily-plans/{plan_date}` / `PUT /api/daily-plans/{plan_date}`：读取或保存草稿任务列表
- `POST /api/daily-plans/{plan_date}/approve`：确认今日清单，解锁执行台
- `PATCH /api/tasks/{task_id}`：更新单个任务完成状态、副航线实际分钟、事项类型、习惯状态或子科目
- `GET /api/carryovers` / `POST /api/carryovers/{id}/resolve`：仅兼容旧数据，新计划不再自动产生待审项（`reschedule` / `split` / `discard`）
- `GET /api/target-suggestions?before_date=YYYY-MM-DD`：读取各科目最近使用过的目标分钟
- `GET /api/calendar-status?month=YYYY-MM`：读取月历每日状态圆点

### 2. 执行、修正与词数
- `GET /api/daily-execution/{plan_date}`：获取当日任务、运行段、时间轴片段、看板统计、词数与修正快捷键
- `POST /api/daily-execution/{plan_date}/tasks`：在执行台临时追加当日活动
- `POST /api/daily-execution/{plan_date}/tasks/start`：开始或切换有效学习计时
- `POST /api/daily-execution/{plan_date}/labels/start`：切到分心、休息、生活或外部打断标签（仅休息和生活允许填写 `reminder_minutes`）
- `POST /api/daily-execution/{plan_date}/stop`：停止当前运行段
- `PUT /api/daily-execution/{plan_date}/auto-stop`：设置或取消当前运行段的自动停止时刻
- `POST|PUT|DELETE /api/daily-execution/{plan_date}/segments[/{segment_id}]`：补记、编辑（带乐观锁 `expected_state`）或删除/撤销时间段
- `POST /api/daily-execution/{plan_date}/time-corrections`：执行快捷或详细时间修正
- `POST /api/correction-shortcuts` / `DELETE /api/correction-shortcuts/{shortcut_id}`：增删常用修正快捷按钮
- `GET|PUT|DELETE /api/vocabulary-counts/{plan_date}`：读取、累计更新或清空当日背单词词数

### 3. 复盘、重置快照与设置
- `GET /api/daily-review/{review_date}` / `POST /api/daily-reviews`：读取单日看板或保存日复盘
- `GET /api/review-navigation?anchor_date=YYYY-MM-DD`：轻量获取自然周步骤条状态
- `GET /api/weekly-review?anchor_date=YYYY-MM-DD`：获取完整周复盘看板与上周同期对比
- `POST /api/weekly-reports/{end_date}/refresh` / `PUT /api/weekly-reports/{end_date}`：生成 AI 周分析或保存周最终稿
- `GET /api/gpt-workbench` & `PUT /api/{daily-review|weekly-review}/{key}/gpt-record`：工作台聚合与 GPT 协作留档保存
- `DELETE /api/daily-data/{target_date}` / `GET .../reset-snapshots` / `POST .../restore`：按日安全清空与快照恢复
- `GET /api/settings` / `PUT /api/settings`：读取或保存全局设置（响应内含 `category_catalog`）
- `POST|PATCH|DELETE /api/settings/effective-labels/{category}[/{label_id}]`：执行台内联管理科目有效细分标签
- `GET /api/system/health` / `GET /api/system/backup-export`：系统健康检查与在线导出 SQLite 备份文件

### 4. 提醒、核对与 Hub

- `GET /api/notifications/status` 返回 `configured`、`preview`、`channel` 和 `message`，用于检查当前通道。
- `GET /api/timer-checks` 列出待核对项。`POST /api/timer-checks/{segment_id}` 处理指定记录。
- `POST /api/daily-execution/{plan_date}/pause` 与 `POST /api/daily-execution/{plan_date}/resume` 用于暂停和恢复。恢复时新建学习段。
- `GET /api/hub/schedule` 与 `GET /api/hub/context` 只读查询，`POST /api/hub/import` 写入今日航线。

## 7C 清单、提醒与核对

`app/routers/routines.py` 为接口入口。`services/routines.py` 读取规则版本、当日例外和打卡记录后在内存投影，GET 不会生成打卡行。所有业务写入先取 `BEGIN IMMEDIATE` 锁。旧计时任务保留原完成逻辑，新航线以总计达标，手动核对优先。复盘按正目标主航线去重，学习有效率分母仅含学习和分心。

| 方法及路径 | 用途 |
| --- | --- |
| GET `/api/routines?day=YYYY-MM-DD` | 读取当天清单、计数、规则、同步失败项、旧记录及汇总时间。事项和规则含近七日已有记录 `recent` 与最近完成日期 `last_completed` |
| POST `/api/routines` | 提交 `rule`。给出 `id` 更新，`once=true` 仅改今天。新增可携带 `hub_item_id` 与 `hub_origin_title` |
| POST `/api/routines/{id}/check` | 提交 `day` 和 `status`，支持 pending、done、skipped、rest。用 `move` 延期本次，撤销时 `reopen=true` 表示同步恢复 Hub |
| POST `/api/routines/{id}/retry` | 重试未确认的 Hub 同步或转交 |
| POST `/api/routines/legacy/{id}` | 明确将一条旧待审记录转成今日待办。已处理的记录拒绝再次转换 |
| POST `/api/routines/options` | `hub_time` 为 HH:MM 或空字符串，空值关闭汇总 |
| POST `/api/tasks/{id}/check` | 今天的 `day`、`completed` 布尔值或 null、可选 `minutes` 和成对的 `start`、`end`。仅分钟记录可通过 `record_id` 替换或撤销。清单保存和补记均接受 UUID 格式的 `request_id` |

规则必填 `title`。类型 `kind` 取 todo 或 habit。`schedule_type` 支持 once_date、daily、weekly、every_n_days 和习惯专用 weekly_goal。日期从 `anchor_date` 起算，周一到周日用 `weekdays` 的 1 到 7 表示。`interval` 为间隔天数，`from_completion` 决定是否顺延。自然周目标 `weekly_goal` 为 1 到 7，`smart` 控制智能提醒。其余字段为 `enabled`、`detail`、`remind_time`、`push_title`。

`services/routine_delivery.py` 每 15 秒只读筛选。写入领取凭据并关闭连接后才请求外部服务，再另开事务处理回执。提醒失联不重复发，Hub 未确认时允许手动重试。真实同步仅用于已配置回环地址与内部凭据的生产模式。同步完成或撤销前先读取对端身份与状态，遇到冲突应去 Hub 核对。跨日转交使用稳定幂等键调用 Hub 的 plan-bundle。周编排仍使用原有只读地址。

## 7C 回环 MCP

仅同机回环可携带 `Authorization: Bearer <DAILY_PLAN_INTERNAL_TOKEN>` 访问以下接口。空配置关闭入口，错误凭据返回 401。反向代理不应暴露内部路径。日、周清单统计由同一投影计算。

- GET `/api/mcp/day-snapshot?date=YYYY-MM-DD` 提供计划、按秒折算的分类分钟、有效率、打卡和复盘字段。
- GET `/api/mcp/period-trends?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD` 接受 1 到 366 天，返回逐日统计、有效时间占比、按小时拆分的分心分钟和习惯达成情况。
- GET `/api/mcp/day-timeline?date=YYYY-MM-DD` 单独返回时间段与没有起止时间的分钟记录。
- POST `/api/mcp/routines-bundle` 默认预检。实际提交必须设置 `dry_run=false` 和唯一 `idempotency_key`。同键同请求返回原结果，内容不同返回 409。支持 `rules`、`todos` 和按编号设置的 `enabled`，不允许操纵计时或覆盖计划。
- 编辑今天及未来的独立一次性待办时，传原 `id` 与 `rule`，只修改明确提供的字段。预演返回 `previous_title`、`had_detail`、`changed_fields`、提醒、日期和 `revision`。提交由网关附上 `expected`，键为 ID 字符串，值为原预演版本。写锁内重新核对，过期返回 409。保留打卡和未指定字段，禁止移动已处理事项、编辑过去事项、关联 Hub 或跨类型转换。周期更新沿用完整规则。

以下示例只预检。

```json
{"todos":["补充用品"],"rules":[{"rule":{"title":"运动","kind":"habit","schedule_type":"weekly_goal","weekly_goal":3,"smart":true,"remind_time":"19:30"}}]}
```

## 已确认计划的目标调整

`PATCH /api/daily-plans/{plan_date}/goals` 只接受今天已确认或已提交的计划。请求示例

```json
{"plan_id":7,"changes":[{"id":21,"previous":90,"minutes":120}]}
```

每条以任务 ID 标识主航线，previous 是打开计划时看到的分钟数，minutes 为 0 至 720。0 只取消目标。服务在同一写锁中先校验整批再原位更新，重新计算完成情况并返回计划。重复 ID 或历史日期返回 422。目标已是提交值时允许重试。目标有冲突时返回 409，detail 包含 id、current 和可为空的 segment。选择自己的修改时使用最新 current 作为 previous。取消正在计时的目标还要明确带回 retain_segment，换段必须重新核对。计划或任务身份改变时需要重新读取。此接口不停止计时，不修改打卡或补记。
