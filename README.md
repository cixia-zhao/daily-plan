# 今日航线（Daily Plan）

一套面向个人深度学习与秩序重建的日常闭环 Web 应用。围绕**晨间定目标 → 执行台真实计时 → 日周复盘与 GPT 协作**三条主线运转，采用暖沙纸书刊视觉风格、SQLite 单文件存储与零构建原生前后端架构。

---

[使用指南](Tutor.md)　[微信通知](#pushplus-微信通知)　[开发与运维索引](docs/README.md)

## 核心功能

1. **今天（`/`）**：按自定主航线科目填写当日目标分钟（支持历史常用分钟快捷候选），一键生成规则或 AI 辅助草稿；支持主副航线互换、子科目切换，以及独立的待办和习惯清单。确认计划后，点「今天」直接进入执行台。
2. **执行（`/execute`）**：航线计时与清单打卡并列。总计达到正目标自动完成，有效严格超过目标显示金勾。底部可核对完成和补记。支持有效学习细分切换、分心与休息/生活活动归类、PushPlus 微信提醒、计时核对、计时卡圆角周长目标进度、预设自动停止、一键「修正时间」（支持划出刚才活动或补回已开始学习，可随时撤销）、英语背单词词数累计，以及历史日期只读回顾与时间段补记（`/execute?date=YYYY-MM-DD`）。
3. **复盘（`/review`）**：同页整合自然周进度条、日复盘与周复盘。自动核算学习有效率（`有效 ÷ (有效 + 分心)`，休息与生活单列不惩罚有效率）、前一日/上周同期对比图表；收尾表单本机防丢暂存，支持一键复制结构化事实与 ChatGPT 深聊并留档。
4. **GPT 工作台（`/gpt-workbench`）与设置（`/settings`）**：管理单日/单周协作提示词模板（支持防抖自动保存与历史留档查阅）；自定义主航线项目（最多 11 项）、晨间偏好、执行与有效细分标签，随时一键导出完整 SQLite 数据库快照。
5. **可安装 PWA**：支持桌面与手机主屏幕独立窗口安装、断网友好提示页与网络恢复自动重连探测，绝不在后台偷偷重放写入请求。

---

## 本地开发与独立预览

### 1. 环境准备（Python 3.12）
```bash
python3.12 -m venv .venv-preview
.venv-preview/bin/pip install -e ".[dev]"
cp -n .env.example .env
```

### 2. 启动独立 UI 预览（推荐验收方式）
使用独立预览数据库 `data/ui-preview.db`，与正式数据完全隔离：
```bash
./preview-ui.sh --lan
```
启动后终端会输出本机与局域网访问地址（默认端口 `8765`，页面顶部带有「UI 预览 · 独立测试数据」横幅）。

### 3. 运行隔离测试套件
```bash
# 1. JS 语法与前端网络恢复单元测试
for f in app/static/*.js app/static/pwa/*.js; do node --check "$f"; done
node tests/network_recovery.cjs

# 2. 全量 Python 单元与接口契约测试（强制使用临时库）
TMP_DB=$(mktemp -d)
env -u DEEPSEEK_API_KEY -u DAILY_PLAN_PUSHPLUS_TOKEN -u DAILY_PLAN_WECOM_CORP_SECRET -u DAILY_PLAN_NTFY_TOKEN \
  APP_RUNTIME=development DAILY_PLAN_NOTIFICATION_CHANNEL=auto DATABASE_PATH="$TMP_DB/test.db" \
  DAILY_PLAN_BACKUP_DIR="$TMP_DB/backups" .venv-preview/bin/python -m pytest -q

# 3. 真实 Chromium 多视口隔离端到端测试
.venv-preview/bin/python tests/run_isolated_browser.py tests/mobile_flows.cjs
.venv-preview/bin/python tests/run_pwa_browser.py

# 提醒交互专项：仅在临时库模拟通知，不外发
.venv-preview/bin/python tests/run_isolated_browser.py tests/notification_time_flows.cjs --preview-notifications
```

全量浏览器回归覆盖 `tests/*_flows.cjs`：普通场景使用 `run_isolated_browser.py`，`notification_time_flows.cjs` 和 `routines_flows.cjs` 额外传入 `--preview-notifications`，`timer_checks_flows.cjs` 使用 `--test-clock 2026-12-10T16:30:00+08:00`，`pwa_flows.cjs` 使用专用 `run_pwa_browser.py`。局域网预览地址每次按当前默认路由动态识别，切换手机热点后以新启动输出为准。

## 待办和习惯

未生成计划也能添加。运动和睡眠默认每天打卡，旧计时记录原样保留。清单支持指定日、每天、指定星期和间隔天数。间隔可固定，也可从上次完成日顺延。习惯还支持自然周自由完成 N 次。各组加号用于新增，点名称查看详情，底部「管理规则」可暂停、恢复和处理旧记录。重置计划不会删除清单。

Hub 的 A 类链接需在站内确认。同日相同编号只加入一次。勾选先本地保存，再尝试同步，失败可重试。撤销时可选择只改本地。未延期且未完成的一次性待办跨日后仅转交标题，已有关联的沿用原事务。预览模拟转交和同步。详见[接口说明](docs/backend-api.md)与[设计定稿](docs/7c-layout/定稿与实施清单.md)。

## Hub 排程联动

联调时分别启动课表 `8767`、Hub `18766` 和今日航线 `8765` 的独立预览。今日航线预览默认从 `http://127.0.0.1:18766/api/daily-schedule` 读取当天已有安排。通过 `PLAN_HUB_API_URL` 可指定只读接口，设为空可关闭。现有正式环境由 [systemd 配置](deploy/systemd/daily-plan.service.d/plan-hub.conf) 通过本机回环访问 Hub。未配置或当天无安排时隐藏周安排。连接失败时提供行内重试。

点 Hub 大节的执行链接会打开「准备执行」。选择归属科目后可开始计时或仅加入今日清单。「今天」页可从「来自周编排」逐项加入，也可用记住的归属一键全部引入。当天同一 Hub 事务只保留一条任务，批量加入采用该事务当天最早未完成的大节，已完成时段仍可单独加入。再次从周编排打开时可沿用原目标。草稿确认和已提交清单变动会预先提示。确认开始才会切换计时。首次引入可确认已有草稿，或用当前主航线和零分钟目标创建今日清单。

科目归属按 Hub 事务记忆，独立学习项也计入有效学习。已有当日记录的事务保留原科目，当天上限仍为 15 项。仅打开页面与拉取排程均为只读，所有导入与计时写入发生在今日航线自己的数据库。

---

## PushPlus 微信通知

今日航线通过 PushPlus 的微信公众号给令牌所属用户发提醒。关闭网页后，服务器仍会检查计时。计时提醒只包含固定文案和站内链接。清单提醒只使用用户填写的脱敏标题或「例行提醒时间到了」，不发送站内名称、详情或学习记录。

| 服务端配置项 | 当前生产配置 | 作用 |
| --- | --- | --- |
| `DAILY_PLAN_NOTIFICATION_CHANNEL` | `pushplus` | 显式选择微信推送。默认值 `auto` 依次选择企业微信、ntfy，跳过 PushPlus。 |
| `DAILY_PLAN_PUSHPLUS_TOKEN` | 已配置，值仅存服务器 | PushPlus 一对一推送令牌，决定收件人。 |
| `DAILY_PLAN_PUBLIC_URL` | 仅在服务器填写 | HTTPS 站点根地址，计时通知打开 `/execute`，清单通知打开 `/?routine=编号`。 |

| 情形 | 微信与计时行为 |
| --- | --- |
| 同一段有效学习连续满 4 小时 | 每段提醒一次，计时继续。暂停、分心、休息、生活活动、外部打断或切换到新学习段后重新计时。 |
| 开始主动休息或生活活动 | 可填 `15～1440` 整数分钟，留空只记录。到点仍在进行才提醒一次，计时继续。 |
| 提前停止、切换或预设停止到点 | 取消该段待发提醒。预设停止早于或等于 4 小时，不触发该段的学习提醒。 |
| 北京时间跨过午夜 | 静默结束在前一天 23:59:59，下次进入今天、执行或复盘页时核对。 |

清单规则的提醒时间按北京时间计算。时间留空就只打卡。每条规则每天最多发送一次，超过 10 分钟的提醒过期。已完成、放下、休息、延期或暂停的事项静默。每周自由次数达标后停止提醒，智能提醒只在剩余天数含今天不超过尚缺次数时启动。

设置中的 Hub 到期汇总默认关闭，开启时建议 09:00。需配置 `PLAN_HUB_API_BASE`、`PLAN_HUB_INTERNAL_TOKEN` 和 `PLAN_HUB_PUBLIC_URL`。每天至多发送一次数量与 Hub 公开链接，无到期项不发送。发送失败或回执不明时不自动重复发送。预览使用模拟回执，不访问真实推送服务。

修改服务器环境文件后重启 `daily-plan.service`。登录后访问 `GET /api/notifications/status`，应看到 `configured=true`、`preview=false`、`channel="pushplus"`。独立预览只模拟提醒。接口受理和手机实际收到消息需分别验证。

## 配置维护与发布

更改 PushPlus 配置或提醒规则时，同一提交同步更新本页和 [PushPlus 配置与排查](docs/pushplus.md) 的同名章节。独立文档还包含首次接入、令牌轮换、发送失败排查以及切回 ntfy 或企业微信的操作。

正式版本、备份与回退步骤见 [交接与发布](HANDOFF.md)。服务器入口与证书续期见 [HTTPS 运维](docs/server-https-entry.md)。
