# 投研 Agent 本地 Trace Viewer

Windows 本地调试工具。Agent 用 OTLP HTTP/Protobuf 发送脱敏 Span，FastAPI 写入 SQLite，Vue 通过 Vite 代理查询 API。无需 Langfuse、Tavily 或外部观测平台；前端不连接数据库。

## Windows 安装与启停

准备 Python 3.11+ 和 Node.js（建议 22 LTS，需满足前端依赖要求）。在项目根目录打开 PowerShell：

```powershell
py -3 -m venv .\tools\trace-viewer\.venv
.\tools\trace-viewer\.venv\Scripts\python.exe -m pip install -r .\tools\trace-viewer\backend\requirements.txt
Push-Location .\tools\trace-viewer\frontend
npm.cmd ci
Pop-Location
.\tools\trace-viewer\start.ps1
```

- 前端：[http://127.0.0.1:5173/traces](http://127.0.0.1:5173/traces)。
- 接收端健康检查：`Invoke-RestMethod http://127.0.0.1:4318/health`。
- 关闭：`.\tools\trace-viewer\stop.ps1`。脚本核对进程 PID、创建时刻、可执行文件和命令行，不会按名称停止 Python 或 Node，不会停止投研 Agent。端口被占用时启动中止，不会停止占用端口的进程。
- 可通过 `start.ps1 -PythonExe C:\path\to\python.exe` 使用其他已安装依赖的 Python。
- 日志与进程记录在 `tools/trace-viewer/.runtime/`；SQLite 默认在 `tools/trace-viewer/data/traces.db`，可用 `TRACE_VIEWER_DB` 指定绝对路径。停止服务不会删除数据。

也可在两个窗口分别手动运行，使用 Ctrl+C 停止（`stop.ps1` 不管理手动启动的实例）：

```powershell
# 后端：从项目根目录
.\tools\trace-viewer\.venv\Scripts\python.exe -m uvicorn --app-dir .\tools\trace-viewer\backend app.main:app --host 127.0.0.1 --port 4318 --no-proxy-headers --no-access-log
# 前端：另一个窗口
Set-Location .\tools\trace-viewer\frontend
npm.cmd run dev
```

## 投研 Agent 配置

确保 Viewer 已启动，确认本机私有数据的处理与保存符合需求，再将 Agent 的 `.env` 中 `OBSERVABILITY_ENABLED` 从 `false` 改成 `true`，按项目原方式重启 Agent Worker：

```dotenv
OBSERVABILITY_ENABLED=false
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf
OTEL_SERVICE_NAME=invest-research-agent
```

Agent 与 Viewer 各自启停。接收器不可用不阻断 Agent 回答，但对应 Trace 可能未保存。停用采集时改回 `false` 并重启 Worker。

## 本地 API 与数据保留

- `POST /v1/traces`：标准 OTLP Protobuf，支持 gzip；OTLP base endpoint 只配到端口，发送时会追加路径。
- `GET /health`：接收端和存储健康检查；`GET /api/stats`：本地聚合计数。
- `GET /api/traces` 与 `GET /api/traces/{trace_id}`：分页列表及完整性标记的详情；`DELETE /api/traces/{trace_id}`：删除本地一条 Trace，不影响业务会话。
- 默认保留 14 天，可通过 `TRACE_VIEWER_RETENTION_DAYS` 设置 1–90 天。单批解压后的请求体上限 1 MiB、最多 2,000 个 Span；单 Trace 最多存 5,000 个 Span、单次详情最多返回 800 个 Span。大结果受限时应查看详情中的截断标记，不把它视为 Trace 的全部数据。

## 数据边界与排查

- Receiver 和前端开发服务器只监听回环地址。不要公开端口或向外转发；服务不提供公网认证。SQLite 仍有私有运行元数据，请保护文件和备份权限。
- 只存脱敏且受限的属性和事件，不采集完整提示词、历史对话、财报文件、证据原文、AKShare 响应或凭据。Receiver 限制请求体、查询范围及大 Trace。
- Run ID、Trace ID 和 Conversation ID 不可互换。一个会话可关联多条 Trace；重新生成、重试不合并到旧 Run。当前不做 API 到 Worker 跨进程 Trace Context。缺失的 token 用量显示 `unavailable`。
- 页面可打开但无数据：先查 `/health`，确认 Worker 已重新加载采集配置，发起一条新问题，再检查 `.runtime/*stderr.log`。启用前的请求不会自动补发。
- 前端测试和构建在前端目录执行 `npm.cmd test`、`npm.cmd run build`；后端测试依赖见 `backend/requirements-dev.txt`。测试数据和真实 Agent Trace 应分开保存。
