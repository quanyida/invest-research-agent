# REQ-AGENT-024：研究过程实时展示与持久化

- 基线：main `2c3a7f5`（PR #37 已合并）
- 分支：`feature/REQ-AGENT-024`
- 实现 Commit：b1daa5c6ec35e1966ed359486efcec073c434225
- 无数据库迁移、无额外 LLM 调用、无前端轮询/SSE 协议替换。

## 架构与交互

之前：`tool_start / tool_end` → 浏览器临时推测进度 → Run 结束后无法可靠回看。
现在：Agent 已执行的业务动作及 EvidenceCollector → Run 级 ResearchProgress → `research_progress` 完整阶段快照 → 原有 `session_events` / API SSE；最终快照与回答同存 `run_results.meta`，API 对账写入对应 Assistant Message 的 `meta.research_progress`，历史会话直接复用。

深度研究显示实际范围；有外部取证的普通聊天才出现面板。取数与文件原文根据真实执行动态产生，不展示工具名或模型思考。不将接口目录查询等同于已取得资料，不将返回链接等同于读过原文，不声称自动完成跨来源核验。日期与点位来自确实返回的指数记录；未经匹配的失败仍保留，同一已核对数据范围的备用来源成功可以解除缺失。其他未尝试获取的事实不由进度面板推断。完成态显示「已回答／未生成」，资料覆盖度只指本轮实际取证，不保证回答所有潜在问题。

## 事件与恢复

`version, run_id, request_id, message_id, attempt, task_status, data_status, answer_status, stages[]`。阶段字段：`stage_id, stage_title, stage_status, activity[], findings[], evidence_refs[], missing_items[], started_at, completed_at`。证据用已有 citation ID 关联；标题、来源和 PDF 页定位复用既有证据数据。活动和结论只使用受控中文与实际发现；传输不附带原始工具参数、模型隐藏推理或完整数据。不同租户仍使用原有权限隔离。

有效 Run 的请求号与消息号同时匹配；Worker 自动重试复用 run_id 时额外校验 attempt。旧请求的迟到结果不进入新消息；异常重试清除旧快照。取消/Worker 失败可写入最后一个有效尝试的快照，不把进行中的动作写成成功。最终快照不依赖短期事件留存。尚未产生业务快照的旧消息不补造历史。未新增在同一个消息上浏览被替代老 Run 的入口；再生成仍沿用项目现有新消息/请求交互。

## 主要文件

- `agent_service/domain/research_progress.py`：业务阶段归并、事实与缺失、证据、异常快照。
- `agent_service/agents/agentscope_runtime.py`：订阅已有执行事件，写最终结果。
- `agent_service/worker/runner.py`、`infrastructure/queue/run_queue.py`：尝试编号和异常收尾。
- `api_service/api/routes/{chat,conversations}.py`、`domain/message_status.py`：SSE、历史恢复和重试隔离。
- `static/assets/{app.js,answer.js,app.css}`、`static/index.html`：时间线、状态、引用、折叠和资产版本。
- `tests/test_research_progress.py`、`test_aktools_mcp.py`、`test_worker_heartbeat_fence.py`、`test_frontend_failure_display.py`：归并、多工具混合场景、Run 隔离及前端显示。

## 已验证

- Windows 全仓回归 960 通过、2 跳过；最后一轮 50 个相关用例通过（含新增混合失败场景和前端微调）。

- 独立 Windows PostgreSQL + API + Worker + 真实 DeepSeek 与 AKTools：深度研究上证指数，出现 5 个阶段快照（范围、取数运行、取数完成、核对运行、定稿）。工具返回 2026-12-25 收盘 3557.737 点；引用可关联本轮实际数据。最终快照从 PostgreSQL、对外历史消息和 SSE 比对一致。真实后端另用 Chromium 验证实时展开、刷新后默认收起和手动打开取证阶段。
- Chromium（确定性测试 HTTP/SSE 服务，非真实模型）：进行中自动展开，失败/部分资料缺失，完成默认收起，刷新历史并展开阶段、PDF 第 67 页链接，以及同一消息先失败后重试不串阶段。对比截图随交付附送。
- 无新模型请求；未修复 Windows 上游 AKTools 并发崩溃。本次真实任务只用单一指数查询；混合失败验证采用可控集成测试。
