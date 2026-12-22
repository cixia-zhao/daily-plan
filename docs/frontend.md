# 前端模块架构与交互契约

前端采用**服务端 Jinja2 模板 + 原生 CSS 设计令牌 + 按页面拆分的无构建 JavaScript**，兼顾极速首屏、高可维护性与离线韧性。

---

## 今天工作区

主导航为今天、复盘、更多。根地址和 PWA 启动时按确认状态分流。`/?view=plan` 及 `/?date=YYYY-MM-DD` 保留计划查看入口。历史复盘可打开当天计划与执行记录。

`app/static/routines.js` 和 `routines.css` 提供两组清单、规则编辑、补记核对、进度条和复盘摘要。计划页将同一个清单节点置于晨间表单下或中间页签，切换页签保留草稿。执行台从 1160px 起以双列展示航线和清单，右侧保留计时台。更窄时使用页签，手机计时抽屉收起后保留迷你条。

进度条以总计除以目标为进度，陶土深浅区分有效和分心，暖金覆盖超额部分。零目标不参与自动完成。悬停、触屏或键盘聚焦可查看完整分钟。系统启用减少动态效果时关闭流光。补记使用请求编号防重，起止时间可留空，带时间段的记录在时间轴修改。

执行日期右侧查看计划，航线卡下方核对完成情况，清单卡外右下管理规则。计划状态的管理规则入口在清单上方。日复盘在学习指标下展示各航线与两组打卡，周复盘展示七天矩阵，收尾表单上方可展开查看。视觉验收见[定稿与实测对照](7c-layout/还原验收/index.html)。外发分析只带清单数量。站内清单无计时入口。设计依据见[四轮定稿](7c-layout/定稿与实施清单.md)。

## 一、脚本加载拓扑

### 1. 全局基础层（由 `base.html` 统一按序 `defer` 加载）
1. `app/static/app.js`：DOM 简写（`$`/`$$`/`esc`）、带 HTTP 状态码的 `api()`、防截断 `toast()`、东八区 `todayIso()`、线性图标 `uiIcon()`、弹窗外侧关闭 `bindDialogBackdropClose()`、单例设置缓存 `ensureSettings()` / `setSettings()`、科目能力查询 `categoryMeta()`、纸面确认窗 `confirmAction()`、按日重置恢复与共享月历弹窗。所有核心能力同步暴露于 `window.DailyPlan`。
2. `app/static/surfaces.js`（`window.PlanUI`）：顶栏当前页指示线、跨页导航轻过渡、可复用页签控制器 `tabs()`、日期参数同步与「回到今天」显隐、`ExecutionSheetDrag` 移动端底部抽屉拖拽手势。
3. `app/static/visuals.js`（`window.PlanVisuals`）：基于 `categoryMeta()` 的科目矿物色板与线性图标渲染、日/周有效投入对比条形与折线/柱状 SVG 图表、时间去向纹理条。
4. `app/static/timeline.js`（`window.ExecutionTimeline`）：读写分离两阶段测量的高帧率可缩放横向时间轴、「点击选中、再点编辑」两步防误触交互、全部时间记录子视图切换。
5. `app/static/time-correction.js`（`TimeCorrectionDialog`）：执行中一键划出活动或补回切换的分屏弹窗控制器与幂等撤销条。
6. `app/static/network-recovery.js` + `app/static/pwa.js`（经 `pwa_controls.html` 加载）：断网横幅、退避重连只读探测、PWA 安装引导与 Service Worker 新版本受控切换。连接恢复后的被动同步保留未确认计时操作的错误提示，用户核对、关闭或重新操作后清除。

### 2. 页面按需模块（由各模板 `{% block page_scripts %}` 加载）
- `timer-checks.js` 与 `timer-checks.css` 由 `base.html` 按页面启用，展示四小时与午夜待核对项，支持确认、修正或删除。
- `hub-bridge.js` 与 `hub-bridge.css` 负责今天页的周安排入口和从 Hub 进入执行页的引入确认。
- `today.js`（`/`）：晨间目标输入与常用/历史分钟悬浮候选、计划草稿编辑、主副航线槽位交换、与执行台共用待办和习惯清单。
- `execution.js`（`/execute`、`/review`、`/execute?date=...`）：
  - 在 `/execute` 运行航线计时、目标周长进度动画、有效细分内联增删改、分心记录、休息与生活到点提醒、自动停止与词数弹窗。
  - 手机/平板的空闲悬浮入口仅显示计时图标，固定右下角；支持鼠标与触屏拖动、靠边停放及本机记住位置。拖动不展开面板、不写计时记录；缩放或旋转后按可见视口和安全区限位，键盘仍可正常打开。
  - 在 `/review` 与 `execution-history` 自动进入轻量 `recordsOnly` 模式，暴露 `window.DailyPlanRecords` 供按需打开时间轴编辑，**空闲时零后台轮询、零重复设置请求**。
- `review.js`（`/review`）：自然周步骤条、日/周数据看板与收尾面板切换、`localStorage` 本机草稿防丢暂存、ChatGPT 提示词一键复制与留档保存。
- `history.js`（`execution_history.html`）：历史日期只读项目概览与内联时间记录联动刷新。
- `settings.js`（`/settings`）：主项目动态增删排序、按科目折叠的有效细分标签卡片、未保存脏状态提示与数据库备份下载。
- `workbench.js`（`/gpt-workbench`）：兼容中文输入法组词（`compositionstart`/`compositionend`）的 `450ms` 防抖自动保存提示词编辑器与历史协作留档查阅。

---

## 二、样式表分层（`app/static/`）

1. `style.css`：全局 `:root` 暖沙纸色彩令牌、基础排版、表单与按钮、全站弹窗、工作台与设置页样式。
2. `surfaces.css`：顶栏胶囊导航、执行台抽屉/桌面双栏骨架、自动停止弹窗与矮横屏自适应（`.is-unpinned`）。
3. `ui-controls.css`：`44×44px` `.ui-icon-button` 规范与快捷时间修正弹窗细节。
4. `visuals.css` / `timeline.css` / `workspace.css`：数据图表纹理、横向时间轴色块、复盘周步骤条与协作区排版。
5. 页面专属样式（置于 `{% block page_styles %}` 最末加载，无需堆砌冗余选择器权重）：`today.css`、`review.css`、`history.css`。

## 回看、核对与复盘

从执行页打开回看时，history.state 保存原日期、页签与滚动位置。返回箭头放弃未应用的目标，开始执行只 PATCH 变化的分钟。打卡和停止计时独立生效。迷你条按当前计时段同步，停止请求携带段 ID 和开始时间。

清单编辑器与规则管理由 routines.js 和 routines.css 维护。分段共用底色，筛选在原列表内淡出和移动。二级页沿用同尺寸外框，跟随视觉视口限高。核对先收起所有表单，快捷方框与展开按钮分开。当前项有补记输入时先保存，切换展开项保留输入。

复盘由 review.js 同步提交日期和数据。同周保留日期按钮，横条按需滚动，两侧按溢出状态渐隐。请求期间原正文可读且不可编辑，响应序号淘汰旧请求。失败重试针对请求的日期。收尾与看板共用进度统计，时间分布说明支持悬停、聚焦、点按和 Esc 收起。

## 日期组件保留项

计划、回看和当天执行共用 `plan_date_button.html` 与 `renderPlanDateButton`。上行年份和星期，下行大字号月日及下折角。点击打开同一状态月历。执行中选择历史日期进入对应计划，保持原计时段。重置和恢复仍在计划页。

复盘日标签保留完整星期、月日、状态点及截断渐隐。独立周复盘在周日之后，第二行显示「本周」，不绑定当前日。替代模式只占设置选定的那一天，第二行显示对应星期，保留当天的日复盘入口。复盘左上不再重复展示所选日期。主航线投入总计的同期范围与每日投入的读图说明放入各自详情。
