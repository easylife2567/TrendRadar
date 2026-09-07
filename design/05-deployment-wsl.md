# 05 · Track A WSL 工作站部署方案

> 上游：[02-architecture.md](02-architecture.md) · 操作手册：[../deploy/wsl/README.md](../deploy/wsl/README.md)
> 状态：代码侧完成，真实 WSL/R2/稳定性验收中（2026-09-07）。

## 1. 边界与目录

WSL Ubuntu 22.04+ 开启 systemd。后端 checkout、Python 虚拟环境和所有活数据位于 WSL ext4；macOS checkout 只用于开发并通过 Git 同步。活 SQLite 永不经 `\\wsl$`、SMB 或 sshfs 打开。

```text
/opt/trendradar/                 root 管理的 checkout
├── .venv/                       服务进程只读
├── config/                      非敏感配置
└── output/                      TRENDRADAR_OUTPUT_ROOT
    ├── news/  rss/              仅 scheduler/crawl 写
    ├── html/  txt/  meta/       管线产物
    └── web/web.db               Web 状态、情感、任务

/etc/trendradar/web.env          API/AI Key，root:600
/etc/trendradar/backup.env       R2/restic 凭据，root:600
/etc/trendradar/restic-password  备份密码，root:600 + 密码管理器副本
```

唯一输出路径优先级：`TRENDRADAR_OUTPUT_ROOT` -> `storage.local.data_dir` -> `<project>/output`。WSL 固定 `LOCAL_RETENTION_DAYS=90`，按配置时区的完整自然日清理。

## 2. systemd 拓扑

| 单元 | 类型 | 作用 |
|---|---|---|
| `trendradar-web.service` | simple | `127.0.0.1:8080`，仅允许写 `output/web` |
| `trendradar-scheduler.service` | oneshot | 消费/创建 pipeline job，执行完整管线 |
| `trendradar-crawl.service` | oneshot | 消费 crawl job，执行轻量抓取 |
| `trendradar-scheduler.timer` | timer | 15/30 分钟启动 scheduler 固定 unit |
| `trendradar-mcp.service` | optional simple | `127.0.0.1:3333`，只经 loopback/SSH |
| `trendradar-backup.timer` | daily | 一致性快照 + restic R2 |
| `trendradar-restore-check.timer` | monthly | 恢复、校验清单、integrity/table counts |

Web 调度器只允许执行：

```text
systemctl start --no-block trendradar-scheduler.service
systemctl start --no-block trendradar-crawl.service
```

polkit 规则同时约束运行用户、verb 和 unit 名称。禁止 transient `systemd-run`。timer 与手动按钮共享 unit，systemd 自然去重；本地非 systemd 开发环境使用同一个 `web_server.job_worker` 的受限子进程降级。

## 3. 安装器契约

```text
sudo deploy/wsl/install.sh \
  [--project-root PATH | --target PATH] \
  --run-user USER \
  [--timer 15|30] [--with-mcp] [--upgrade]
```

安装器必须：拒绝 root 运行用户并验证用户存在；创建所有 output 子目录及 ownership；执行 locked `uv sync`；幂等保留现有 Key；渲染固定 unit 和窄 polkit；重复安装/升级时重启 Web 并刷新 timer；未配置 R2 时保持备份 timer 禁用。代码与 `.venv` 通过 `ProtectSystem=strict` 对服务进程只读。

## 4. macOS 远程开发

Windows OpenSSH 仅允许 Private 网络和受信任 LAN 来源，不做路由器端口转发。macOS：

```bash
ssh -N -L 8080:127.0.0.1:8080 <windows-user>@<windows-host>
cd web_server/frontend
VITE_API_PROXY_TARGET=http://127.0.0.1:8080 npm run dev
```

Vite 默认值即为 loopback 8080。后端不启用 CORS，不绑定 `0.0.0.0`。MCP 若启用，单独转发 3333。

## 5. Cloudflare 发布策略

当前没有域名，Web/MCP 均保持 loopback。取得域名并完成发布门禁后，仅发布 Web：

```yaml
ingress:
  - hostname: radar.example.com
    service: http://127.0.0.1:8080
  - service: http_status:404
```

MCP 没有 ingress。公网 GET 保持公开，所有写方法由 API Key 保护；边缘设置默认 60 rpm、analytics 10 rpm，生产关闭 docs，完成手机 4G 和外部端口扫描后才发布。

## 6. R2/restic 一致性备份

目标固定为 Cloudflare R2。`create_snapshot.py` 对每个 `.db` 使用 SQLite backup API，并加入报告、脱敏配置和 SHA-256 manifest。restic 加密上传后执行：

```text
keep-daily 14
keep-weekly 8
keep-monthly 12
```

禁止直接 tar 活数据库。月度演练先 `restic check --read-data-subset=5%`，再恢复最新快照到临时目录，验证 manifest 的大小/哈希、每个数据库 `PRAGMA integrity_check` 和每张关键表可计数。

## 7. 验收门禁

- 空目录 clone + 首装、重装、`--upgrade`、15/30 timer、手动任务均通过。
- Windows/WSL 重启后 Web、timer、可选 MCP 自愈。
- macOS 只经 SSH 隧道完成全部页面/API；局域网扫描不到 8080/3333。
- Web 无 news/rss 写权限，管线与查询并发一小时无锁错误，90 天保留生效。
- R2 随机快照在断开原数据后可恢复并查询。
- 连续 7 天无锁库、服务异常重启和备份失败后，才从 `web-v0.4-rc1` 推进正式版。

上述项目依赖真实 Windows/WSL/R2，macOS 代码测试不能替代，也不得标记为已通过。

## 8. Docker 定位

现有 Docker `webserver` 仍是旧静态报告服务，不包含本轮 FastAPI Track A；本轮不升级、不删除。Track B、桌面发行版和纯视觉完善均进入后续 backlog。
