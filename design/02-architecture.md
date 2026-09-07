# 02 · 总体架构与关键技术决策

> 上游文档：[01-goals.md](01-goals.md) · 下游：[03-api-design.md](03-api-design.md)、[04-frontend-design.md](04-frontend-design.md)、[05-deployment-wsl.md](05-deployment-wsl.md)

## 1. 架构总图

```
                         ┌─────────────────────────────┐
                         │ macOS: editor · Vite · browser│
                         └──────────────┬──────────────┘
                                        │ SSH local forward /api
                 ┌──────────────────────┴──────────────────────┐
                 │            WSL 工作站（Ubuntu）               │
                 │                                              │
                 │                    ┌────────────────────┐   │
                 │                    │ trendradar-web     │   │
                 │                    │ 127.0.0.1:8080     │   │
                 │                    │  ├ GET 查询/SPA     │   │
                 │                    │  └ 写 web/web.db    │   │
                 │                    └─────────┬──────────┘   │
                 │                              │ import       │
                 │         │          ┌─────────▼──────────┐   │
                 │                    │ trendradar-mcp      │   │
                 │     loopback/SSH   │ 127.0.0.1:3333      │   │
                 │                    │ （现有 FastMCP）     │   │
                 │                    └────────────────────┘   │
                 │                                              │
                 │  ┌─────────────────────────────────────────┐ │
                 │  │ fixed scheduler/crawl systemd units       │ │
                 │  │  timer 与手动 API 启动同一固定 unit        │ │
                 │  │  python -m trendradar（现有完整管线）      │ │
                 │  │  采集→AI分析→报告→推送→落库               │ │
                 │  └───────────────────────┬─────────────────┘ │
                 └──────────────────────────┼───────────────────┘
                                            │ 写入
                                            ▼
                              output/news/{date}.db  output/rss/{date}.db
                              output/web/web.db
                                            ▲
                                            │ 只读（mode=ro）
                              trendradar-web / mcp_server 共同消费
```

## 2. 九项关键技术决策

### D1 · Web 层是薄壳，业务逻辑全部复用 MCP 工具层 ⭐ 本设计的第一原则

**决策**：`web_server` 包**不实现**任何查询/分析逻辑，直接 import
`mcp_server/tools/` 下的类（`DataQueryTools`、`AnalyticsTools` 等）与
`mcp_server/services/`（`DataService`、`ParserService`、`CacheService`）。

**理由**（已核实的现状）：
- `AnalyticsTools`（[mcp_server/tools/analytics.py](../mcp_server/tools/analytics.py)，约 2600 行）已实现
  话题趋势、生命周期、爆火检测、趋势预测、平台对比、时期对比、关键词共现、聚合去重
- 工具方法返回 `Dict`（不是序列化字符串），天然可直接 JSON 化为 HTTP 响应
- MCP server 自己就是 `asyncio.to_thread(...)` 包同步工具（见
  [mcp_server/server.py:212](../mcp_server/server.py#L212)），Web 层照抄此模式即可

**推论（架构不变量）**：今后新功能一律先沉到 `mcp_server/tools|services` 层，
MCP 与 Web 作为两个消费者共享。**禁止**在 `web_server` 里出现直连 SQLite 的查询。
（唯一例外见 D7 的 AI 执行层，它本身就是新增的共享能力。）

**代价**：`mcp_server` 从"独立子系统"变为"共享业务层"，包名与位置名不副实。
接受暂不重命名（避免无谓 churn），在包 docstring 标注双重职责；
若未来第三方消费者出现再考虑抽出 `trendradar/services/`。

### D2 · 新建 `web_server` 顶层包，独立服务进程

```
web_server/
├── __init__.py
├── __main__.py        # CLI 入口：python -m web_server [--host --port]
├── app.py             # ASGI app 工厂 + 中间件（认证/日志/限流）
├── api/
│   ├── news.py        # 热榜/历史/搜索        → DataQueryTools
│   ├── topics.py      # 趋势/爆火/预测        → AnalyticsTools
│   ├── sentiment.py   # 情感分析（含AI执行）   → AnalyticsTools + trendradar.ai
│   ├── rss.py         # RSS 查询             → DataQueryTools
│   ├── system.py      # 状态/健康/手动触发     → SystemManagementTools
│   └── reports.py     # 历史报告文件服务
├── auth.py            # X-API-Key 校验（依赖注入）
├── ai_runner.py       # AI 执行通道（见 D7）
└── static/            # 前端构建产物（git 提交 dist，见 D4）
```

**决策**：与 `mcp_server` 平级的**独立进程**（`127.0.0.1:8080`），不合并进 MCP 进程。
`pyproject.toml` 增加 `[project.scripts] trendradar-web = "web_server.app:run"`，
与现有 `trendradar-mcp` 入口对称。

**理由**：生命周期不同（web 常驻高频、MCP 按需）；故障域隔离；
且现有 MCP 入口零改动。网络暴露策略由 D8 分离：Web 可发布，MCP 仅 SSH。

### D3 · 框架：FastAPI

**决策**：采用 FastAPI（新增 1 个 pinned 依赖；starlette/uvicorn 反正已随
fastmcp 引入）。同步工具方法直接写成 `def` 端点，自动跑线程池，
与 MCP server 的 `asyncio.to_thread` 语义一致。

**理由**：自动 OpenAPI 文档（`/docs`）对产品化与前后端协作价值大；
pydantic 校验挡住脏参数；生态成熟。备选方案纯 Starlette（零新依赖）被否：
省一个依赖换来手写校验与文档，不值。

### D4 · 前端：Vue 3 + Vite + ECharts，构建产物入库

**决策**：源码放 `web_server/frontend/`（Vite 项目），构建产物输出到
`web_server/static/` **并提交 git**。

**理由**：
- "产品化"目标（04 文档的页面与图表复杂度）超出无构建模式的可维护范围
- ECharts 在中文生态/文档/时序图表现上最顺手；Vue 3 组合式 API 足够轻
- dist 入库使**部署侧可以完全不装 Node**（uv sync + systemd 即完事），
  保住"轻量部署"的项目立场；开发者改前端时本地 `npm run build`
- 沿用项目现有约定：**不用 TypeScript**（仓库现有 JS 均为 plain JS），
  样式用 design tokens 手写 CSS（延续 `docs/assets/style.css` 风格），
  i18n 复用 `docs/assets/i18n.js` 的字典模式重写为 Vue 版

### D5 · 数据访问铁律：存储域分离，新闻数据只读

**决策**：存储划分为两个域，规则不同：

| 存储域 | 内容 | 归属 | Web 进程权限 |
|---|---|---|---|
| **新闻数据域** | `output/news|rss/{date}.db` | scheduler/crawl oneshot | **严格只读**：一切 Web 查询使用 `file:...?mode=ro` |
| **Web 状态域** | `output/web/web.db` | Web + 固定 worker | 读写；情感结果、AI/系统任务状态 |
| **工作台数据域** | `output/workbench/workbench.db`（Track B） | 工作台引擎 | 本轮不实现 |

**理由**：
- 根除 Web 层锁库导致管线写入失败的可能
- 读写分离让"Web 挂了不影响推送"成为结构保证
- **Track B 修正（2026-08-26）**：工作台（[08](08-workbench-design.md)）天然写密集
  （任务状态/勾选/产物索引）。若维持"Web 一律只读"的旧表述，届时必然
  被打破并污染新闻库。域分离让两个原则各自成立：
  新闻库的只读性永不妥协，工作台的写入有自己的家。
- 情感结果表 `ai_sentiment_results` 已迁入 `web.db`。启动时幂等读取旧 news
  日库并复制，旧表保留但停止写入；新建 news 库不再创建该表。

`ParserService(readonly=True)` 已使用 SQLite `mode=ro`；systemd 将 Web 的
`ReadWritePaths` 收窄到 `output/web`。活 SQLite 不允许经 `\\wsl$`、SMB、
sshfs 或其他网络挂载由 macOS 直接访问。

### D6 · 调度：systemd timer 拉起现有管线，不写守护进程

**决策**：`trendradar-scheduler.timer` 定期（15/30 分钟可配）启动固定的
`trendradar-scheduler.service`；手动 API 也只启动这个 unit。
`trendradar-crawl.service` 消费 `web.db` 中的轻量任务。Web 只能经窄 polkit
规则对这两个固定 unit 执行 `start --no-block`，不使用任意 `systemd-run`。

**理由**：调度器（[trendradar/core/scheduler.py](../trendradar/core/scheduler.py)）
本就是"每次运行解析当前时段 + `already_executed` 幂等判重"的被动触发设计；
Docker 部署也是同思路（supercronic 每 30 分钟跑一次，
见 [docker/entrypoint.sh](../docker/entrypoint.sh)）。timer 周期比 Docker 默认
更密（15 分钟），`rank_history` 粒度更细、趋势曲线更平滑，而管线在
非活跃时段自然空转，成本为零。**核心管线代码零改动。**

### D7 · 情感分析的 AI 执行通道（Web 层唯一新增的"业务"）

**现状**：`AnalyticsTools.analyze_sentiment()` 收集新闻并**生成结构化
AI 提示词**，但把执行留给调用方。MCP 场景下由 AI 客户端自己消化提示词。

**决策**：新增 `web_server/ai_runner.py`：
拿到 `analyze_sentiment()` 生成的提示词 -> 调 `trendradar/ai/client.py`
（litellm，读 `config.yaml` 的 `ai:` 段，与管线 AI 同一套配置与 key）->
结果 JSON（`json-repair` 兜底解析并要求顶层对象）-> 写入
`output/web/web.db` 的 `ai_sentiment_results` -> 更新持久化任务 -> 前端轮询。

**护栏**：进程级 `asyncio.Semaphore(1)` 串行化；结果按
`(topic, date_range, prompt_hash)` 缓存（复用 `CacheService`，TTL 6h）+
落库去重；每日调用上限（默认 50 次，环境变量可调）。

**为什么放 web_server 而不下沉**：它是对 tools 层产物的"编排"而非新查询逻辑；
若未来 MCP 也要执行 AI 分析，再下沉为共享服务（D1 的例外条款）。

### D8 · 对外发布：Web 可进 Cloudflare Tunnel，MCP 永远仅 loopback/SSH

**决策**：域名和安全验收前不开放公网。未来 `cloudflared` 只把 Web 8080
发布到一个域名；MCP 3333 不设置 ingress：

```yaml
# /etc/cloudflared/config.yml（示意）
tunnel: <tunnel-id>
credentials-file: /etc/cloudflared/<tunnel-id>.json
ingress:
  - hostname: trendradar.<你的域名>
    service: http://127.0.0.1:8080
  - service: http_status:404
```

**理由**：
- 家宽 CGNAT 下无需端口转发；零入站端口、自动 TLS
- 项目已在 CF 生态（Pages 静态站），域名复用同一账号
- WSL 的 NAT 网络/IP 漂移问题被彻底绕开（隧道从内向外发起）
- Web/MCP 均绑定 `127.0.0.1`；开发经 Windows OpenSSH 私有局域网隧道访问
- MCP 不具备公网认证面，本轮明确禁止公网路由

**备选与否决**：frp（需自备公网 VPS，多养一台机器）；
Tailscale（优秀但只解决"自己访问"，不解决"对外发布"）；
公网 IP + 端口转发（家宽普遍不满足前提）。

### D9 · 运行边界与唯一 output root（Track A 已落地，桌面版延期）

**决策**：所有数据消费者解析同一个精确 `output_root`，优先级为：
`TRENDRADAR_OUTPUT_ROOT` -> `storage.local.data_dir` -> `<project>/output`。
`TRENDRADAR_DATA_ROOT` 与 `web.data_root` 仅兼容一个版本，按“包含 output 的
目录”解释并发出弃用提示。Web、MCP、管线、状态、报告、日志和备份都使用
这一根路径。

macOS 与 WSL checkout 通过 Git 同步，但后端 checkout 与活数据留在 WSL ext4。
`create_app(mode)` 继续保留本地/服务模式边界；Track B、单进程桌面调度和桌面
打包属于后续 backlog，本轮不以未实现的内部线程作为架构前提。

## 3. 请求流与数据流

**写路径（不变）**：
```
systemd timer → python -m trendradar → DataFetcher(热榜+RSS)
  → AI 分析/筛选/翻译 → 报告生成 → 通知推送 → StorageManager 写 output/{type}/{date}.db
```

**读路径（新增）**：
```
浏览器 → SSH 隧道（未来可选 CF Web Tunnel）→ trendradar-web
  → FastAPI 路由（def 端点，线程池）→ mcp_server/tools/*（Dict 返回）
  → ParserService（mode=ro 连接）→ output/{type}/{date}.db
  → JSON 响应（CacheService TTL 缓存热点查询）
```

**AI 路径（新增，唯一）**：
```
POST /api/analytics/sentiment/run
  → analyze_sentiment() 生成提示词 → ai_runner 调 trendradar/ai/client
  → 202 + task_id → json-repair 解析 → web.db 落库/更新任务 → GET 轮询
```

## 4. 失败与降级行为

| 组件故障 | 影响 | 行为 |
|---|---|---|
| scheduler 挂 | 数据停在旧时点 | web 照常服务旧数据；系统页红灯 + 下次采集时间超期提示 |
| web 挂 | 页面打不开 | 管线推送完全不受影响；systemd 自动拉起 |
| cloudflared 挂 | 外网不可达 | 本地 127.0.0.1 仍可用；CF 侧 5xx；systemd 拉起 |
| AI key 失效/欠费 | 情感分析失败 | 管线的 AI 推送同样失败（同配置）；web 情感端点返回明确错误码 |
| 某日库损坏/缺失 | 该日查询空 | tools 层现状即如此（返回空/None）；前端友好提示"该日无数据" |

## 5. 目录总览（改造后）

```
TrendRadar/
├── trendradar/          # 核心管线（不动）
├── mcp_server/          # MCP 服务 + 共享业务工具层（只增 readonly 参数类小改）
├── web_server/          # ★ 新增：Web API + 静态前端
│   ├── frontend/        #   Vue 3 + Vite 源码（开发时）
│   └── static/          #   构建产物（提交 git，部署侧免 Node）
├── deploy/wsl/          # ★ 新增：安装脚本 + systemd 单元 + cloudflared 配置模板
├── config/              # 配置（不动；新增 web 段见 03 §7）
├── output/              # 唯一数据根：news/rss/html/txt/web
└── design/              # 本设计文档
```
