# 今日航线发布与交接

## 已验证的生产版本

| 项目 | 2026-12-22 发布记录 |
| --- | --- |
| 站点 | [今日航线](https://120.55.53.215/) |
| 应用提交 | `3e8866c79c82778f24505e8e861599d085059143` |
| 上一版 | `b4c97dcb0873fea1cde4e8c0d1c0b0cf6f0f2aa8` |
| 发布前备份 | `/var/backups/daily-plan/predeploy-pwa-3e8866c-20261222-165135.db` |
| 发布结果 | `/var/backups/daily-plan/deployment-pwa-3e8866c-20261222-165135.json` |
| 通知 | 保留 [PushPlus](docs/pushplus.md)，独立验收确认 `channel=pushplus`，未发送测试通知。 |

本地与服务器各通过 292 项隔离测试。备份副本两次迁移通过，原字段值不变，完整性及外键正常。默认习惯为运动与睡眠，未导入预览数据。生产迁移与验证副本逐表相同。发布后独立验收 6 个受保护页面和 42 个静态资源，外网 HTTPS、登录跳转与未登录 API 拦截正常。未更改生产环境配置。

## 发布校验值

- 源码归档 SHA256 为 `e09bef96ac00bb7bc912f6c700920d2e27486195e70d93ea6c000be74b319ee4`。
- 离线依赖 SHA256 为 `ab250f45e4a5e54ffa8bea41e56b6deb2768b13f453f99dcc5896f5dfe96c228`。

## 发布

取得发布授权后使用 [服务器维护入口](docs/server-https-entry.md#服务器维护授权入口)。以 `/opt/daily-plan/current` 实际指向为准，记录前一版本。仅打包已审查的应用提交，核对源码和离线依赖的 SHA256。将下列变量设为完整提交哈希、服务器上的归档路径和预期校验值，逐步执行，每步成功后再继续。

```bash
release="/opt/daily-plan/releases/$commit"
python3 /opt/daily-plan/current/deploy/release.py stage "$commit" \
  --source-archive "$source_tar" --archive-sha "$source_sha" \
  --wheel-archive "$wheel_tar" --wheel-sha "$wheel_sha"
"$release/.venv/bin/python" "$release/deploy/release.py" precheck "$commit"
"$release/.venv/bin/python" "$release/deploy/release.py" deploy "$commit"
"$release/.venv/bin/python" "$release/deploy/release.py" verify "$commit"
```

- `stage` 在新目录安装依赖并跑临时库测试。`precheck` 在备份副本上验证迁移。
- `deploy` 停服后做最终备份，逐表核对迁移结果，原子切换版本并验证。`verify` 再独立检查页面、通知通道、静态资源和服务。
- 从外网检查 HTTPS、登录和执行页。将运行版本、备份位置、实际通知通道和验证结果更新到本页。历史发布详情可用 `git log -- docs/releases` 追溯。

## 回退

仅通知故障时先按 [通道切换说明](docs/pushplus.md#发送参数与切换) 恢复可用通道。回到 `e0bfaac` 前须先切回 ntfy 并核验，旧版无法识别 `pushplus`。

程序回退前先对当前数据库做一致性备份，检查旧版本与现有表结构、配置的兼容性。停服后将 `current` 用同目录临时符号链接原子切回已核对的上一版本，重启 `daily-plan.service`，用该版本自己的解释器运行 `verify`。保留上线后产生的新记录，禁止直接用发布前快照覆盖现库。
