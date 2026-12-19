# 今日航线 HTTPS 运维

公网入口为 [今日航线](https://120.55.53.215/)。本页记录 HTTPS 和证书维护，应用版本、备份与切换步骤见 [交接与发布](../HANDOFF.md)。

## 运行结构

```text
浏览器 → 120.55.53.215:443 → Nginx → 127.0.0.1:8000
                                        ↓
                                daily-plan.service
                                        ↓
                          /var/lib/daily-plan/daily_plan.db
```

- 服务器：阿里云 Ubuntu 24.04.2，公网 IP `120.55.53.215`，当前内网地址 `172.25.63.250`。
- Nginx 仅绑定该内网地址的 80、443 端口，由云端公网映射访问；不绑定通配地址的 443，以免与现有 Tailscale 监听冲突。
- HTTP 的 ACME 验证路径提供证书挑战文件，其他请求跳转 HTTPS。
- HTTPS 转发到应用，保留生产密码登录和 Secure 会话 Cookie。

## 配置文件

| 仓库文件 | 服务器安装位置 |
| --- | --- |
| `deploy/nginx/daily-plan-ip.conf` | `/etc/nginx/sites-available/daily-plan-ip` |
| `deploy/systemd/daily-plan-cert-renew.service` | `/etc/systemd/system/daily-plan-cert-renew.service` |
| `deploy/systemd/daily-plan-cert-renew.timer` | `/etc/systemd/system/daily-plan-cert-renew.timer` |
| `deploy/reload-daily-plan-cert.sh` | `/usr/local/libexec/daily-plan-cert-reload` |
| `deploy/certbot-resolv.conf` | `/etc/daily-plan/certbot-resolv.conf` |
| `deploy/systemd/daily-plan-cert-renew.service.d/dns.conf` | `/etc/systemd/system/daily-plan-cert-renew.service.d/dns.conf` |

站点通过 `/etc/nginx/sites-enabled/daily-plan-ip` 启用。证书服务使用专用 DNS 只读挂载，修改 systemd 配置后执行 `systemctl daemon-reload`。更换服务器时先核对内外网地址、监听端口和证书路径。

## 服务器维护授权入口

仅在获授权的维护操作中使用以下入口。

1. 从已配置 SSH 授权的设备连接 `codexdev@120.55.53.215`；小米平板当前有 `aliyun` 别名，其他设备不一定有。
2. 服务器上的现有密钥路径 `/home/codexdev/.ssh/mistake-review-root` 可认证同机 `root@127.0.0.1`。
3. 进入服务器后，仅执行本次维护所需的有限命令，例如：

```bash
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes \
  -i /home/codexdev/.ssh/mistake-review-root root@127.0.0.1 \
  'systemctl is-active daily-plan nginx daily-plan-cert-renew.timer'
```

密钥路径在服务器上，不在平板上。不能读取、输出、复制或提交密钥内容，不能关闭主机身份校验。新设备需要独立配置自己的登录授权；Git Pull 不会同步认证凭据。此入口仅用于用户授权的维护，不代表允许修改其他服务或安全策略。

## HTTPS 证书与自动续期

- 证书：Let's Encrypt 公网 IP 证书，`shortlived` 配置，约 160 小时有效期。
- Certbot 5.4.0 安装于独立环境 `/opt/daily-plan-certbot`，不会改变应用 Python 环境。
- 证书名称：`daily-plan-public-ip`，运行文件位于 `/etc/letsencrypt/live/daily-plan-public-ip/`；由 Certbot 管理，不能把私钥放入 Git。
- 验证目录：`/var/lib/daily-plan-acme`，使用 HTTP-01 的 webroot 方式。
- `daily-plan-cert-renew.timer` 每天 00:00、12:00 触发，并随机延后最多一小时；失败后服务每 30 分钟重试。
- 续期成功后先检查 Nginx 配置，再重载证书。
- ACME 请求必须绕过服务器代理；服务命令已移除大小写 HTTP、HTTPS 和 ALL proxy 环境变量。

首次重建时，先安装 Nginx，并只启用 80 端口的挑战路径和 HTTPS 跳转；没有证书时不要加载最终 HTTPS 配置。确认外部能取到挑战文件后，在管理员会话中签发：

```bash
env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
  -u http_proxy -u https_proxy -u all_proxy \
  /opt/daily-plan-certbot/bin/certbot certonly \
  --non-interactive --agree-tos --register-unsafely-without-email \
  --preferred-profile shortlived --webroot \
  -w /var/lib/daily-plan-acme --ip-address 120.55.53.215 \
  --cert-name daily-plan-public-ip
```

签发后再安装最终配置、验证并启用 Nginx 和续期定时器。如果首次安装后的 Nginx 仍占用通配 80 端口，改成指定地址监听时需要重启 Nginx，普通重载可能出现端口冲突；这不会重启应用或覆盖数据库。

续期演练命令（在服务器管理员会话中运行）：

```bash
env -u HTTP_PROXY -u HTTPS_PROXY -u ALL_PROXY \
  -u http_proxy -u https_proxy -u all_proxy \
  /opt/daily-plan-certbot/bin/certbot renew \
  --cert-name daily-plan-public-ip --dry-run \
  --no-random-sleep-on-renew --run-deploy-hooks \
  --deploy-hook /usr/local/libexec/daily-plan-cert-reload
```

## 验证与故障排查

- 执行 `systemctl list-timers daily-plan-cert-renew.timer` 和 `journalctl -u daily-plan-cert-renew.service`。一次性任务执行完可以是 `inactive`，检查 `Result=success` 和定时器是否运行。
- 检查证书实际有效期、专用 DNS、挑战路径和 Nginx 重载结果。演练使用测试签发环境。
- 从外网核验 HTTP 跳转、HTTPS 证书链、登录页、静态资源和未登录私有 API 的 401 响应。切换入口前，先确认备用入口在外网可达。回退只恢复对应站点配置，先运行 `nginx -t` 再重载，保留数据库和有效证书。
