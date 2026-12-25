# TrendRadar Track A · WSL 工作站部署

状态：代码侧已具备部署能力；空白 WSL、Windows 重启、R2 恢复和 7 天稳定性仍需在真实工作站验收。

本部署把活数据与所有 SQLite 写操作留在 WSL ext4。macOS 只负责编辑前端、运行 Vite 和浏览器，通过 SSH 隧道访问 WSL API；不要通过 `\\wsl$`、SMB、sshfs 或网络文件系统直接打开活数据库。

```text
macOS: Git checkout + Vite + browser
                    │ SSH -L 8080
Windows/WSL: FastAPI + fixed systemd jobs + SQLite
                    │ consistent snapshots
Cloudflare R2: encrypted restic repository
```

## 安全边界

- Web 固定绑定 `127.0.0.1:8080`，MCP（可选）固定绑定 `127.0.0.1:3333`。
- 无论采用直连 Caddy HTTPS 还是 Cloudflare Tunnel，公网**只发布 Web 8080**，绝不映射或放行 MCP 3333。
- 所有 `POST/PUT/PATCH/DELETE /api/*` 都要求 `X-API-Key`；GET 默认公开，公网部署强烈推荐开启 `TRENDRADAR_PUBLIC_ACCESS_MODE=public_daily`（每日全景公开只读，管理与写端点锁 Key）或 `TRENDRADAR_REQUIRE_READ_KEY=true`（全站私密）。
- 密钥只放 `/etc/trendradar/web.env` 和 `/etc/trendradar/backup.env`，权限为 `root:root 0600`。

## 运行单元

| 单元 | 职责 | 写权限 |
|---|---|---|
| `trendradar-web.service` | FastAPI、SPA、情感任务状态 | 仅 `output/web` |
| `trendradar-scheduler.service` | 完整采集/AI/报告/推送管线 | `output` |
| `trendradar-crawl.service` | 消费 `web.db` 中的轻量抓取任务 | `output` |
| `trendradar-scheduler.timer` | 每 15 或 30 分钟启动固定 scheduler unit | 无独立写入 |
| `trendradar-mcp.service` | 可选 MCP，loopback only | 由 systemd 沙箱约束 |
| `trendradar-backup.timer` | 每日 SQLite 一致性快照 + restic 上传 | `output/web/backup-status.json` |
| `trendradar-restore-check.timer` | 每月恢复、校验清单、SQLite 完整性和表计数 | 临时目录 |

Web 只能通过 polkit `start --no-block` 启动 `trendradar-scheduler.service` 或 `trendradar-crawl.service`，不能拼接或启动任意命令。timer 和手动按钮启动同一个 unit，由 systemd 去重。

## 安装

前提：Ubuntu 22.04+、WSL systemd 已开启、Python 3.12/uv/openssl/curl 可用，项目 checkout 位于 WSL ext4（推荐 `/opt/trendradar`）。

```ini
# /etc/wsl.conf
[boot]
systemd=true
```

在 Windows 终端执行 `wsl.exe --shutdown`，重开 WSL 后：

```bash
sudo git clone <repo-url> /opt/trendradar
cd /opt/trendradar
sudo bash deploy/wsl/install.sh --project-root /opt/trendradar --run-user "$USER" --timer 15

# 可选 MCP
sudo bash deploy/wsl/install.sh --project-root /opt/trendradar --run-user "$USER" --timer 15 --with-mcp

# checkout 已由管理员更新后，幂等刷新依赖、unit 和服务
sudo bash deploy/wsl/install.sh --project-root /opt/trendradar --run-user "$USER" --timer 15 --upgrade
```

`--target` 是 `--project-root` 的兼容别名。安装器拒绝 root 作为运行用户，验证用户存在，创建 `output/news|rss|html|txt|web|meta` 并设置运行用户所有权。systemd 的 `ProtectSystem=strict` 使代码和虚拟环境对服务进程只读。

首次安装会生成管理员 Key。用 `sudoedit /etc/trendradar/web.env` 填入新轮换的 `AI_API_KEY`；不要把该文件复制回仓库。WSL 默认写入 `LOCAL_RETENTION_DAYS=90`。

## macOS 本地开发，数据留在 WSL

这正是推荐方式，不需要在 macOS 再部署完整后端或复制数据库：

1. Windows OpenSSH Server 仅允许 Private 网络配置文件和受信任局域网来源；不要在路由器做端口转发。
2. 先在 Windows 上确认 `http://127.0.0.1:8080/api/system/status` 可访问。
3. macOS 建立隧道：

   ```bash
   ssh -N -L 8080:127.0.0.1:8080 <windows-user>@<windows-host>
   ```

4. macOS checkout 通过 Git 分支与 WSL checkout 同步，然后启动 Vite：

   ```bash
   cd web_server/frontend
   VITE_API_PROXY_TARGET=http://127.0.0.1:8080 npm run dev
   ```

Vite 默认代理目标就是 `http://127.0.0.1:8080`。后端不启用 CORS，也不绑定 `0.0.0.0`。如果还需 MCP，另开 `-L 3333:127.0.0.1:3333` 隧道。

## Cloudflare R2 加密备份

安装 `restic`，创建专用 R2 bucket/最小权限凭据，然后编辑：

```bash
sudoedit /etc/trendradar/backup.env
sudo install -m 0600 -o root -g root /dev/null /etc/trendradar/restic-password
sudoedit /etc/trendradar/restic-password
sudo systemctl enable --now trendradar-backup.timer trendradar-restore-check.timer
```

`backup.env` 示例：

```dotenv
RESTIC_REPOSITORY=s3:https://<account-id>.r2.cloudflarestorage.com/<bucket>
RESTIC_PASSWORD_FILE=/etc/trendradar/restic-password
AWS_ACCESS_KEY_ID=<r2-access-key>
AWS_SECRET_ACCESS_KEY=<r2-secret-key>
AWS_DEFAULT_REGION=auto
```

restic 密码必须另存密码管理器；丢失后备份不可恢复。`backup.sh` 先用 SQLite backup API 复制每个数据库，再加入报告、脱敏配置和 SHA-256 清单；不会 tar 活数据库。保留策略是 14 日、8 周、12 月。月度恢复会运行 `restic check`、清单校验、每库 `PRAGMA integrity_check` 和关键表计数。

手动演练：

```bash
sudo systemctl start trendradar-backup.service
sudo journalctl -u trendradar-backup.service -n 100 --no-pager
sudo systemctl start trendradar-restore-check.service
sudo journalctl -u trendradar-restore-check.service -n 100 --no-pager
```

## 对外公开访问（两种方案并列，二选一勿混用）

公网访问无论采用哪种方案，都必须严格守住同一条边界：**仅对外暴露 Web（`127.0.0.1:8080`），MCP（`127.0.0.1:3333`）永远仅限本机回环 / SSH 隧道访问**。请根据部署形态二选一，避免同时启用 Caddy 与 Cloudflare Tunnel 造成双公网入口。

### 两种应用层保护策略（两种公网方案通用）

| 策略 | `/etc/trendradar/web.env` 配置 | 行为与适用场景 |
|---|---|---|
| **策略 A：公开看每日全景 + 管理接口锁 Key（推荐）** | `TRENDRADAR_ENV=prod`<br>`TRENDRADAR_PUBLIC_ACCESS_MODE=public_daily`<br>`TRENDRADAR_TRUST_PROXY=true` | 访客免登录即可访问 `/daily` 每日热点全景、历史日期列表、单条排名轨迹及静态报告；所有写操作、AI 触发、系统运维状态与全量检索端点强制要求 `X-API-Key`；生产模式关闭 `/docs` 与 `/redoc`；限流仅在回环反代下按真实客户端 IP 分桶（`TRENDRADAR_ENV=production` 亦兼容视同 `prod`）。 |
| **策略 B：全站私密访问** | `TRENDRADAR_ENV=prod`<br>`TRENDRADAR_REQUIRE_READ_KEY=true`<br>`TRENDRADAR_TRUST_PROXY=true` | 所有 `/api/*` 读写端点一律要求 `X-API-Key`，适合仅个人/团队使用或配合 Cloudflare Access 登录墙。 |

---

### 方案二（当前主推）：服务器直连 HTTPS（Caddy + 腾讯云 DNSPod）

适用于具备独立公网 IP 的 Linux 服务器（如新加坡 Ubuntu 24.04），无需迁移域名 NS 到 Cloudflare：保留腾讯云 DNSPod 解析，由本机 **Caddy** 自动申请/续期 Let's Encrypt（或 ZeroSSL）证书，并将 HTTPS 流量反代至 `127.0.0.1:8080`。

```text
访客浏览器 ──HTTPS(443)──▶ Caddy (80→443 跳转 + 自动 TLS + 剥离伪造 IP 头)
                                │ 仅反代 127.0.0.1:8080
                           trendradar-web.service (FastAPI + SPA)
                           (MCP 127.0.0.1:3333 永不对外映射)
```

#### 1. 腾讯云 DNSPod 添加 A 记录

在腾讯云 DNSPod 控制台为域名（以 `zrjcuc.xyz` 为例）添加主机记录 `@` 的 `A` 记录，指向服务器公网 IPv4（TTL 默认 `600`），并确认全球解析生效：

```bash
dig +short zrjcuc.xyz A
```

#### 2. 放行云安全组与服务器 UFW 端口

在云厂商安全组及服务器防火墙（UFW）**仅放行**以下入站端口：

- `TCP 80`：Let's Encrypt / ZeroSSL HTTP-01 证书签发与续期挑战、自动 308 跳转 HTTPS
- `TCP 443`：公网 HTTPS 访问
- `TCP 22`：管理员 SSH（建议限制来源或密钥登录）
- **`TCP 8080` 与 `TCP 3333` 严禁对外放行**

```bash
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw status verbose
```

#### 3. 配置 `/etc/trendradar/web.env` 并重启 Web 服务

执行 `sudoedit /etc/trendradar/web.env`，确保包含推荐的公网 `public_daily` 配置（保留既有 `TRENDRADAR_API_KEY` 等密钥不动）：

```dotenv
TRENDRADAR_ENV=prod
TRENDRADAR_PUBLIC_ACCESS_MODE=public_daily
TRENDRADAR_TRUST_PROXY=true
```

重启 Web 服务使配置生效：

```bash
sudo systemctl restart trendradar-web.service
```

#### 4. 一键部署 Caddy HTTPS（幂等）

```bash
sudo bash /opt/trendradar/deploy/wsl/setup-https.sh \
  --domain zrjcuc.xyz \
  --email <你的通知邮箱，可选> \
  --project-root /opt/trendradar
```

脚本自动完成：
- 从 Caddy 官方 Debian/Ubuntu apt 源（含官方 GPG keyring）幂等安装 `caddy`（已安装时跳过，亦支持 `--skip-install`）；
- 渲染 `deploy/wsl/Caddyfile.template` 至 `/etc/caddy/Caddyfile`（带受管标记、强制 `header_up -CF-Connecting-IP` 与 `header_up X-Forwarded-For {remote_host}` / `header_up X-Real-IP {remote_host}` 防客户端伪造 IP 绕过限流、`encode zstd gzip`、2MB 请求体上限与基础安全响应头、仅反代 `127.0.0.1:8080`、显式拒绝 3333 及非回环地址）；
- 收紧证书目录 `/var/lib/caddy` 权限为 `0700`，安装 `/etc/systemd/system/caddy.service.d/trendradar-hardening.conf`（`UMask=0077` 确保私钥 `0600`、`ProtectSystem=full`、`PrivateTmp=true`、`NoNewPrivileges=true`）；
- 执行 `caddy validate` 校验并启用/重载 `caddy.service`；
- 核查 `/etc/trendradar/web.env` 配置与是否存在双入口冲突（若 `trendradar-cloudflared.service` 仍在运行会给出停用提示）。

> **证书自动续期**：Caddy 在后台自动完成 Let's Encrypt / ZeroSSL 证书申请与到期前自动续期，无需额外 cron 或 certbot；只需保持 TCP 80/443 可达且 `caddy.service` 运行即可。后续执行 `install.sh --upgrade` 不会覆盖 `/etc/caddy/Caddyfile`；卸载时 `uninstall.sh` 默认仅安全停用受管 Caddy 并移除 TrendRadar drop-in，传入 `--purge-https` 才会删除受管 `Caddyfile`（第三方 Caddyfile 绝不触碰）。

#### 5. 公网功能与安全边界验证

```bash
# 1. 服务状态与监听面（确认 8080/3333 仍只绑定 127.0.0.1）
systemctl is-active trendradar-web caddy
ss -lntp | grep -E ':(80|443|8080|3333)'

# 2. HTTP 80 自动跳转 HTTPS 443（应返回 308 -> https://zrjcuc.xyz/）
curl -I http://zrjcuc.xyz/

# 3. 公开每日全景可用，管理端点与 /docs 严格隔离
curl -fsS https://zrjcuc.xyz/api/daily/latest/overview | head -c 200
curl -s -o /dev/null -w '%{http_code}\n' https://zrjcuc.xyz/api/system/status      # 应返回 401
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://zrjcuc.xyz/api/pipeline/run # 应返回 401
curl -s -o /dev/null -w '%{http_code}\n' https://zrjcuc.xyz/docs                   # prod 应返回 404

# 4. 检查安全响应头（无 Server: Caddy / uvicorn，有 CSP、nosniff、SAMEORIGIN）
curl -sI https://zrjcuc.xyz/daily | grep -iE '^(server|content-security-policy|x-content-type-options|x-frame-options|referrer-policy):'
```

---

### 方案一（保留备用）：Cloudflare Tunnel（`setup-tunnel.sh`）

适用于无公网 IP（如 WSL / 家庭宽带 / NAT 内网主机）或需要 Cloudflare Zero Trust Access 边缘登录墙的场景（仅出站连接，零入站端口）。**若已启用方案二 Caddy，请勿同时启用本服务。**

1. 在 Cloudflare Zero Trust 控制台（Networks -> Tunnels）创建隧道，复制 `TUNNEL_TOKEN`，并添加一条 Public Hostname 指向 `http://127.0.0.1:8080`（**严禁映射 3333**）。
2. 在服务器运行幂等安装脚本（自动安装官方 `cloudflared` 并配置 `trendradar-cloudflared.service`）：

   ```bash
   sudo bash deploy/wsl/setup-tunnel.sh --project-root /opt/trendradar --run-user "$USER"
   ```

3. 将 Token 写入受保护环境文件（`root:root 0600`，Token 通过 `EnvironmentFile` 注入，绝不暴露在命令行参数中）：

   ```bash
   sudoedit /etc/trendradar/cloudflared.env   # 填入 TUNNEL_TOKEN=...
   sudoedit /etc/trendradar/web.env           # 开启上述策略 A 或 B 的环境变量
   sudo systemctl restart trendradar-web.service
   sudo systemctl enable --now trendradar-cloudflared.service
   ```

4. 验证状态与公网安全隔离：

   ```bash
   systemctl is-active trendradar-web trendradar-cloudflared
   curl -fsS https://<你的域名>/api/daily/latest/overview | head -c 200
   curl -s -o /dev/null -w '%{http_code}\n' https://<你的域名>/api/system/status   # 策略 A/B 均应返回 401
   curl -s -o /dev/null -w '%{http_code}\n' https://<你的域名>/docs                # prod 应返回 404
   ```

> 若更偏好本地 YAML 配置文件模式，可参考 `deploy/wsl/cloudflared-config.example.yml`。

## 验证

```bash
# 无需真实数据的本地 fixture：24/24
bash deploy/wsl/smoke_api.sh --fixture

# WSL 活服务
bash deploy/wsl/smoke_api.sh http://127.0.0.1:8080

# 单元与监听面
systemctl is-active trendradar-web trendradar-scheduler.timer
ss -lntp | grep -E ':(8080|3333)'
```

正式发布前还必须完成：空目录安装、重装、升级、Windows 重启自愈；Web 与管线并发一小时无锁错误；局域网扫描不到 8080/3333；随机 R2 快照在断开原数据后可查询；连续运行 7 天无锁库、服务重启或备份失败。

取得域名后只把 Web 8080 接入 Tunnel，并完成 WAF、默认 60 rpm、analytics 10 rpm、生产关闭 docs、手机 4G 和外部端口扫描，再发布 `web-v0.4`。Docker 仍是旧静态报告模式，本轮不升级也不删除。
