# REQ-AGENT-027 开发报告：递归交接摘要

基线：`a7a8593`（PR #40 合并后的 GitHub main）。在独立 Windows worktree 开发，未修改本地 main、业务数据库或运行中的服务。

## AgentScope 2.0.12 源码核对

- 本机安装包的 METADATA 确认为 2.0.12。框架在 `agent/_agent.py` 的 ReAct 每步调用 `compress_context()`，通过 `MiddlewareBase.on_compress_context` 进入原生实现。原生用 `_prepare_model_input()` 和模型的 `count_tokens` 比较 `trigger_ratio × context_size`，再按 `reserve_ratio` 选取旧前缀和保留后缀。
- `ContextConfig` 支持覆盖 `compression_prompt`、`summary_schema` 和 `summary_template`。但 2.0.12 固定调用 `generate_structured_output()`；原生超窗重试可以从最旧端丢弃消息，随后直接更新 `AgentState.summary/context`。中间件没有“提交之前的实际源覆盖范围”回调，不能只凭触发时间、轮次或原生调用成功认定覆盖范围。
- 复用原生计数、阈值、切分、提示词入口和状态格式。小适配将切分对齐到完整的 API 问答轮、保留 N 轮，并用同一计数器应对积压；模型实际收到的连续前缀 ID 必须与计划一致。继承的结构化方法只在内存里适配返回值，HTTP 请求发自由 Markdown，不发 JSON Schema 或工具。中文底稿取自之前确认的 Codex Local Compaction 翻译，加投研口径和出处约束。
- `Agent.observe()` 只把原始消息追加到 Context，不恢复 summary。新 Run 先用已提交的 Markdown 构造 `AgentState(summary=...)`，再 observe 最近 N 轮。框架按 `system → summary（标注历史交接，不是新指令）→ 原始对话` 装配请求；原有长期记忆注入保持独立。前台只保留已有工具结果裁剪与请求上限，不运行第二个摘要。单个 Run 本身超过模型窗口仍走现有安全上限。

## 交付与边界

`RunCompleted → Outbox Summary 消费者 → API 已投影的完整历史 + 已提交交接 → AgentScope 临时状态压缩 → 核对实际前缀及再次核对 API 快照 → Agent DB 版本 CAS + 消费凭据同事务`。

- 旧有效版本仅作为递归输入；不重新发送其覆盖过的原始历史。无新增可压缩轮次则无模型调用；模型/历史/租约/CAS 失败不替换已提交版本。回放、乱序和多副本不能使覆盖游标回退。历史更正使指纹不符时，不注入过期摘要；后续基于权威历史重建。
- 原文继续完整归 API DB；Agent DB 只有租户隔离的 `conversation_handoffs` 行。没有工具轨迹、长期记忆、分段、总览或摘要检索索引副本。现有原文回查工具仍在。
- 保留 #40 答复持久化事务、租约与 Worker fencing、Memory 独立消费、API/Agent 分库及 SSE。后台未完成时，新 Run 不等待，使用旧有效交接或最近原文。
- `017` 删除旧派生表和任务结构，并提供回滚 SQL。历史迁移不改。回滚恢复空结构；需恢复旧派生行时必须提前备份。已有 Outbox 及消费凭据保留。未应用到运行中的服务。
- 风险：API 权威历史分页不完整或单个最早完整轮次就无法放入模型窗口时，停止前移、保留旧值，由 Outbox 记录重试或最终错误；最近 N 轮之外的精确原文仍可按需查询。生效前需停旧 Worker、迁移后再启新版；不混跑。旧局部配置 `CONVERSATION_SUMMARY_ENABLED` 已退役，使用 `CONTEXT_HANDOFF_ENABLED`，并保持共享订阅政策一致。

## 文件

- 新增压缩适配 `agents/handoff.py`、提示词 `agents/handoff_prompt.txt`、原始对话配对 `agents/canonical_turns.py`、持久化 `infrastructure/database/handoff_store.py`，以及 `017` 迁移和回滚。
- 修改 `agentscope_runtime.py`、`chat_context.py`、`application/run_completed.py`、Worker 入口、配置、工具注册和 API/Agent DB 校验；没有修改 API 业务实现、Memory Service 或历史迁移。
- 删除旧 `conversation_summary.py`、`summary_service.py`、摘要搜索及其专用测试、脚本和评测集。长期记忆评测保留。新增 `tests/test_handoff.py`、`tests/test_canonical_turns.py`；旧 Outbox fencing、重试、通知、独立消费者语义保留并改为对新表验收。
- 更新数据库拓扑、Outbox 架构、工具文档及评测指南；旧会话历史 V2 文档仅保留退役提示与跳转。精确文件清单见本提交的 `git show --name-status`。

## 验证

- Windows / 隔离 PostgreSQL 16.10：最新全量 **991 通过、1 项既有依赖弃用警告**。覆盖 Chat、Research、SSE 与 Memory 回归。
- 已验证 017 初装 → 回滚（旧任务结构恢复、Outbox 未回滚、017 迁移登记清除）→ 重装；API/Agent 分库结构与权限通过 bootstrap 校验。
- 原生压缩测试使用真实 AgentScope 2.0.12；模型响应使用夹具，覆盖实际 OpenAI 兼容 HTTP 请求、不发送结构化输出工具/Schema，及 Markdown Prompt、生效范围、原文保留、跨 Run 恢复、超窗不得跳过前缀、失败重试、乱序、版本 CAS、旧 token 不可提交。未调用外部付费模型，未对用户运行中的服务做端到端部署验收。
- 长期记忆评测 CLI 运行清单校验（45 例、49 探针），不是重跑真实 Memory 模型评测。
