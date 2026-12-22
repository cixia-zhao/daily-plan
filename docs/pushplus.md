# 微信提醒配置与排查

[回到项目首页](../README.md#pushplus-微信通知)　[查看发布与回退](../HANDOFF.md)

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

## 首次接入或更换令牌

1. 用收件人的微信登录 [PushPlus](https://www.pushplus.plus/)，关注公众号，按平台要求完成实名认证。在「一对一推送」获取令牌。认证按次收费，核对资料后再提交。普通实名账户可以使用微信渠道，费用和额度以平台为准。[实名认证说明](https://www.pushplus.plus/doc/function/verify.html)　[发送额度](https://www.pushplus.plus/doc/guide/use.html)
2. 参考 [环境变量示例](../deploy/daily-plan.env.example)，在生产服务器的 `/etc/daily-plan/daily-plan.env` 设置上表三项。每项保留一个生效值，文件由 root 持有，权限 `0600`。令牌只在受保护的配置入口填写，严禁写入仓库、网页设置、数据库、日志、命令行参数或截图。
3. 站点基址必须使用 HTTPS，填写根地址，省去路径、账号、查询串和片段。服务端负责追加执行页路径。当前使用服务器主动向 PushPlus 发送 HTTPS 请求，无需配置企业微信的可信 IP、回调域名或加密密钥。
4. 在授权维护窗口重启服务，按上表核对状态。需要实机核验时，在本人实际休息时设置 15 分钟提醒，确认微信能收到、打开链接能进入执行页且计时仍继续。自动化验证统一使用临时数据库和模拟发送器。

## 提醒从哪里算起

假设 08:00 开始学习，11:59 切到分心，12:04 恢复学习。下一次学习提醒最早在 16:04。系统按记录的每个学习段计算，无法感知未记录的离开。确认「还在学」后，同一段继续计时且不重复敲门。实际早已停止时可在核对弹窗修正结束时间。

## 收不到时查什么

| 现象 | 检查方法 |
| --- | --- |
| 状态显示 `preview=true` | 当前为模拟环境，正式收件请从生产站点核对。 |
| `configured=false` 或通道不符 | 检查通道拼写、令牌是否为空、基址格式和服务重启结果。配置就绪只表示发送器已加载。 |
| 未产生提醒 | 查看计时段是否连续、活动分类和提醒分钟数，以及是否先停止、切换或跨过午夜。 |
| 显示已错过或发送未确认 | 服务端约每 3 秒检查。迟到超过 10 分钟的提醒过期，发送中超过 2 分钟未确认的记录标为失败。避免重复打扰，发送失败后不会自动重发或切到 ntfy。 |
| 已受理但微信没有消息 | 在 PushPlus 查看发送记录、实名认证和额度，核对关注的公众号、微信通知权限及免打扰。已经送交平台的消息无法撤回。 |

## 发送参数与切换

[发送器](../app/services/notification_channels.py) 向 `https://www.pushplus.plus/send` 发 JSON POST，使用 `channel=wechat`、`template=html`，超时 5 秒。省略 `topic` 和 `to`，只面向本人。接口返回 `code=200` 且含流水号时标记受理。`905` 提示需要实名认证。[PushPlus 消息接口](https://www.pushplus.plus/doc/guide/api.html)

需要切回其他通道时，先核对下表凭据，再修改 `DAILY_PLAN_NOTIFICATION_CHANNEL`，重启并核验状态。一次只使用一个通道。切换无需恢复数据库。

| 选项 | 所需配置 |
| --- | --- |
| `ntfy` | `DAILY_PLAN_NTFY_URL`、`DAILY_PLAN_NTFY_TOPIC`、`DAILY_PLAN_NTFY_TOKEN`。使用受限主题与发布令牌，手机用只读订阅。自托管服务由 `daily-plan-ntfy.service` 运行，监听 `127.0.0.1:8099`，由 Nginx 转发。 |
| `wecom` | `DAILY_PLAN_WECOM_CORP_ID`、`DAILY_PLAN_WECOM_CORP_SECRET`、`DAILY_PLAN_WECOM_AGENT_ID`、`DAILY_PLAN_WECOM_TO_USER`。`DAILY_PLAN_WECOM_PUBLIC_URL` 可覆盖通用基址。确认应用可见范围、可信 IP 和微信插件绑定。 |

## 维护约定

变更配置项、默认值、生产选项、提醒条件或消息内容时，同一次提交更新本文和 [README](../README.md#pushplus-微信通知) 的「PushPlus 微信通知」一节。修改环境变量时同步更新 [空值示例](../deploy/daily-plan.env.example)。调度规则见 [reminders.py](../app/services/reminders.py) 与 [timer_guard.py](../app/services/timer_guard.py)。
