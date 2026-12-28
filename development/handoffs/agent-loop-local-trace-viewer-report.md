# Windows 本地 Agent Trace Viewer：开发与验收

## 基线与改动边界

最新 `origin/main` 为 `8c3936c2b5efb5e0c0f3eba9a10c73aaf0b0da5d`。沿用 [PR #50](https://github.com/quanyida/invest-research-agent/pull/50) Draft 的 `7ddcde7` 开发记录，基于其分支提交后续变更，并由本 PR 独立面向 main 评审。原 Langfuse 与 Tavily 验收已被本机方案取代；旧验收记录仍可在 PR #50 的历史版本查看。未合并、未部署，不改变 Tavily 或其他数据源的现有启用配置与注册。

- **复用**：AgentScope 2.0.12 原生 `TracingMiddleware`（Reply、Model、Tool），Chat/Research 共用入口；框架前置拦截的工具错误仍按结构化事件记录。复用入队前的字段白名单、真实用量和按 Run 隔离上下文。
- **替换**：Langfuse 5.3.0 SDK、键值配置、专用字段和导出链路全部移出新版。使用 [标准 OTLP HTTP/Protobuf](https://opentelemetry.io/docs/specs/otlp/) 和 OpenTelemetry HTTP Exporter 1.45.2，无远程服务器、代理、容器或外部观测平台。
- **不变**：Agent Loop 业务流程、API/Worker 通信与既有 PostgreSQL 均未改；没有新增业务数据库表或跨进程 Trace Context 传播。

```text
AgentScope Reply / LLM / Tool
  → Span 白名单和结构摘要（同步拷贝，原始 Span 不进入队列）
  → 有限 BatchSpanProcessor（异步）
  → 127.0.0.1:4318/v1/traces（OTLP/Protobuf）
  → FastAPI 二次白名单 → 独立 SQLite WAL
  → 查询 API → Vite 代理 → Vue /traces、/traces/:id → SVG 瀑布
```

## Receiver、存储与 API

- 标准 `POST /v1/traces` 使用官方消息定义，遍历 ResourceSpans、ScopeSpans 和 Span，支持 gzip/identity、部分接受响应及非法载荷拒收。解压后最多 1 MiB，最多 2,000 Span/批、5,000 Span/Trace，详情最多返回 800 个 Span并明示截断。
- `traces`：保存根 Span、业务 ID、经脱敏的用户标识、耗时和状态摘要；索引支持常用时间、ID、服务、状态查询。`spans`：以 `(trace_id, span_id)` 为主键，存父级、真实起止时间、状态及安全字典。批量 UPSERT 幂等，旧重复上报不会覆盖较新信息，支持迟到的根和子 Span。默认保留 14 天，删除 Trace 级联删除 Span，完全独立于业务 PostgreSQL。
- `GET /api/traces`：有限时间范围和页数，支持 Run、Conversation、Message、Trace ID、标签、服务和状态。`GET /api/traces/{trace_id}` 返回树连接信息。`DELETE /api/traces/{trace_id}` 仅删除本地 Trace。`GET /api/stats` 提供总量、成功/失败、平均和 P95、24 小时数量。`GET /health` 校验存储可用。

## 隐私和限制

只导出 AgentScope 自身 Span。保留真正的层级、时间、工具/模型名、状态、字符数和真实 Token。不存在真实 Usage 时显示 `unavailable`；成功上报的 0 仍是有效值。脱敏在 SDK 的异步队列之前完成，Receiver 对同机直发的请求再校验。不开启任意请求头、系统代理或重定向；未上传原始问题、历史、提示词、工具回包、凭据或堆栈。问题筛选基于固定分类词（如「指数」「年报」），并非全文搜索。相同会话的多个 Run 用不同 Trace，不串联成一条。

两个进程默认只监听回环。Receiver 拒绝非回环来访、非本地 Host/Origin；该工具不是可公开访问的多用户鉴权服务。SQLite 仍含业务标识，须保护文件与备份权限。异步队列有界且不是可靠消息队列，接收器不可用或队列过载会丢 Trace，但不会阻塞 Agent 回答。未经过 Agent Reply 的快速路径不采集；默认关闭。大型 Trace 瀑布图允许水平、垂直滚动、折叠及缩放，不把部分显示当成数据全量。前端构建有 bundle-size 提示，无构建失败。

## 实测：真实问题和浏览器

在 Windows 隔离验证中，用项目模型配置向真实 Agent 提问上证指数最近两个交易日的收盘点位和点差；走原 AgentScope Loop 和真实 AKTools，再调用本地计算工具。OTLP 接收器与业务服务分开，SQLite 重启后仍可通过 Run ID / Conversation ID 读回。

- Trace `eacac6d351c09e942e278c2fd234e9a1`，Run `245d0165-9e27-42e7-a164-f1c2088341af`（仅验收数据）。
- Reply 22.159 秒；四次 DeepSeek LLM 调用、两次 `mcp__aktools__get_data`（1.714 秒、35 毫秒）、一次 `calculate_evidence`（21 毫秒）。八个 Span 都有真实起止时间，七个子 Span 的 Parent Span ID 均指向同一 Reply；全为 OK。
- 首个 LLM Span 10.892 秒，模型真实用量为 3,911 输入 / 145 输出 Token。另一并发请求只有 Reply + LLM 两个 Span，Trace ID 与 Run ID 均不同。再用两个独立 Windows Agent 进程并行接入同一个独立 Receiver，每个均有专属 Reply + LLM 树，无串线。
- 独立验收进程关闭开关时可回答、该 Run 查回 0 Span；接收端关闭时仍返回回答，导出异步失败。恢复接收器后，先前两棵 Trace 从同一 SQLite 文件读回。
- 检查实际入库结果无验收用原文标记、原始问题、回答或项目凭据。标准 OTLP 集成测试也验证了 gzip、重复/迟到写入和存储上限。真实 Chrome 页面验证筛选、展开/折叠、时间轴缩放和 LLM/MCP/Local 详情。

**截图为 Chrome 访问本地 Vue 后从实际 SQLite Trace 读取的结果，并非示意图或 API 拦截数据。**

![本地 Trace 列表：按真实 Run ID 筛选](agent-loop-local-trace-list.png)

![真实 Reply / LLM / MCP / Local 瀑布及用量](agent-loop-local-trace-waterfall.png)

## 回归与主要文件

- Windows + 独立 PostgreSQL 16 全量：`1121 passed，1 个已有 Starlette 弃用警告（79.61 秒）`。
- Receiver 专项 9 项；Agent OTLP 专项 14 项（含并发隔离、失败/关闭、实际 Protobuf、凭据和入队前清洗），计入全量。
- Vue 单元测试 4 项，生产构建通过。确定性页面测试还覆盖失败 MCP、用量缺失。PowerShell 一键启动、健康检查、代理、拒绝外部 Origin 和仅停止本脚本进程均实际验证。真实投研验证使用隔离数据；未重启业务服务。
- [Windows 启动说明](../../tools/trace-viewer/README.md)。

| 文件 | 说明 |
| --- | --- |
| `.env.example`、`requirements.txt`、`services/agent-service/pyproject.toml` | 本机 OTLP 配置与标准依赖 |
| `services/agent-service/agent_service/agents/{agentscope_runtime,otel_tracing}.py`、`tests/test_otel_tracing.py` | 追踪注册、隔离、脱敏与回归；接替 `langfuse_tracing.py` / 旧测试 |
| `tools/trace-viewer/backend/{app,tests}/`、`backend/requirements*.txt` | 解析、SQLite、API、边界验证 |
| `tools/trace-viewer/frontend/{src,tests}/` 及 Vite、Node 锁文件 | 列表、SVG 瀑布、详情和前端测试 |
| `tools/trace-viewer/{README.md,start.ps1,stop.ps1,.gitignore}` | Windows 说明与启动/停止 |
| `development/handoffs/agent-loop-local-trace-*` | 替换 Langfuse 开发报告及旧 OTLP 导出的示意图，保存真实截图 |
