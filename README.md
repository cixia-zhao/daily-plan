# 今日航线（Daily Plan）

一套面向个人深度学习与秩序重建的日常闭环 Web 应用。围绕**晨间定目标 → 执行台真实计时 → 日周复盘与 GPT 协作**三条主线运转，采用暖沙纸书刊视觉风格、SQLite 单文件存储与零构建原生前后端架构。

---

[使用指南](Tutor.md)　[微信通知](#pushplus-微信通知)　[开发与运维索引](docs/README.md)

## 核心功能

1. **今天（`/`）**：按自定主航线科目填写当日目标分钟（支持历史常用分钟快捷候选），一键生成规则或 AI 辅助草稿；支持主副航线互换、子科目切换，以及无原生弹窗的内联纸面待审池（重排、拆小、放下）。
2. **执行（`/execute`）**：专注课程推进与秒级时间段记录。支持有效学习细分切换、分心与休息/生活活动归类、PushPlus 微信提醒、计时核对、计时卡圆角周长目标进度、预设自动停止、一键「修正时间」（支持划出刚才活动或补回已开始学习，可随时撤销）、英语背单词词数累计，以及历史日期只读回顾与时间段补记（`/execute?date=YYYY-MM-DD`）。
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

全量浏览器回归覆盖 `tests/*_flows.cjs`：普通场景使用 `run_isolated_browser.py`，`notification_time_flows.cjs` 额外传入 `--preview-notifications`，`pwa_flows.cjs` 使用专用 `run_pwa_browser.py`。局域网预览地址每次按当前默认路由动态识别，切换手机热点后以新启动输出为准。

## Hub 排程联动

联调时分别启动课表 `8767`、Hub `18766` 和今日航线 `8765` 的独立预览。今日航线预览默认从 `http://127.0.0.1:18766/api/daily-schedule` 读取当天已有安排。通过 `PLAN_HUB_API_URL` 可指定只读接口，设为空可关闭。现有正式环境由 [systemd 配置](deploy/systemd/daily-plan.service.d/plan-hub.conf) 通过本机回环访问 Hub。未配置或当天无安排时隐藏周安排。连接失败时提供行内重试。

点 Hub 大节的执行链接会打开「准备执行」。选择归属科目后可开始计时或仅加入今日清单。「今天」页可从「来自周编排」逐项加入，也可用记住的归属一键全部引入。当天同一 Hub 事务只保留一条任务，批量加入采用该事务当天最早未完成的大节，已完成时段仍可单独加入。再次从周编排打开时可沿用原目标。草稿确认和已提交清单变动会预先提示。确认开始才会切换计时。首次引入可确认已有草稿，或用当前主航线和零分钟目标创建今日清单。

科目归属按 Hub 事务记忆，独立学习项也计入有效学习。已有当日记录的事务保留原科目，当天上限仍为 15 项。仅打开页面与拉取排程均为只读，所有导入与计时写入发生在今日航线自己的数据库。

---

## PushPlus 微信通知

今日航线通过 PushPlus 的微信公众号给令牌所属用户发提醒。关闭网页后，服务器仍会检查计时。消息只含固定提醒文案和「打开今日航线」链接，任务名、活动名和学习记录留在站内。

| 服务端配置项 | 当前生产配置 | 作用 |
| --- | --- | --- |
| `DAILY_PLAN_NOTIFICATION_CHANNEL` | `pushplus` | 显式选择微信推送。默认值 `auto` 依次选择企业微信、ntfy，跳过 PushPlus。 |
| `DAILY_PLAN_PUSHPLUS_TOKEN` | 已配置，值仅存服务器 | PushPlus 一对一推送令牌，决定收件人。 |
| `DAILY_PLAN_PUBLIC_URL` | `https://120.55.53.215` | HTTPS 站点根地址，消息链接追加 `/execute`。 |

| 情形 | 微信与计时行为 |
| --- | --- |
| 同一段有效学习连续满 4 小时 | 每段提醒一次，计时继续。暂停、分心、休息、生活活动、外部打断或切换到新学习段后重新计时。 |
| 开始主动休息或生活活动 | 可填 `15～1440` 整数分钟，留空只记录。到点仍在进行才提醒一次，计时继续。 |
| 提前停止、切换或预设停止到点 | 取消该段待发提醒。预设停止早于或等于 4 小时，不触发该段的学习提醒。 |
| 北京时间跨过午夜 | 静默结束在前一天 23:59:59，下次进入今天、执行或复盘页时核对。 |

修改服务器环境文件后重启 `daily-plan.service`。登录后访问 `GET /api/notifications/status`，应看到 `configured=true`、`preview=false`、`channel="pushplus"`。独立预览只模拟提醒。接口受理和手机实际收到消息需分别验证。

## 配置维护与发布

更改 PushPlus 配置或提醒规则时，同一提交同步更新本页和 [PushPlus 配置与排查](docs/pushplus.md) 的同名章节。独立文档还包含首次接入、令牌轮换、发送失败排查以及切回 ntfy 或企业微信的操作。

正式版本、备份与回退步骤见 [交接与发布](HANDOFF.md)。服务器入口与证书续期见 [HTTPS 运维](docs/server-https-entry.md)。
