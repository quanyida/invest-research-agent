# 开发交付：Source 归属与 Evidence 精确去重

- REQ-ID：REQ-AGENT-034
- 分支：`feature/REQ-AGENT-034`；基线：`a464aba6a68843eff0aa798883cab1d63aca548e`
- 实现及回归断言提交：`c51c52c916c726d9c860548d6cc30bfbd5c85dfe`

## 改造前后

原系统有名称和渠道等来源元数据，也给 Evidence 编号。File Workspace 按租户、用户、会话隔离，按内容保存文件，并对同一请求地址维护版本。grep 和 read_file 各自产生片段，有页码时在链接加 `#page=`；历史接口并未透传文件哈希、版本和位置，网页引用列表按 URL（包括页码锚点）聚合。Collector 根据工具+参数用于查找执行记录，而不是跨工具辨认精确相同片段。

改造后一个 Source 可以归属多个 Evidence。Source 的 ID 只用于归属及聚合，不替换 E 编号，也不改变 `citation_support` 对同发布站点的既有独立性判定。

## 来源身份

- 文件：版本化 SHA-256 ID，由可信 Workspace 返回的文件 SHA-256、文件版本、文档原始公开 URL（无 URL 时用范围内的 file_id），以及 tenant/user/conversation 共同确定。身份不使用文件名。Workspace 的版本是同一请求来源的修订序号，所以即使 bytes 再次出现，也不把不同版本并作一个源。不同用户、租户、会话的文件不归为同一 Source；权限本身仍由 Workspace 和 RLS 执行，不依赖哈希保密。
- 网页：已有可靠 URL 时，以规范化地址识别。保守统一 scheme/host/default port/空路径；保留 query 与 fragment，防止误把带查询参数/路由的不同页面并在一起。没有可靠来源或一个未拆分结果横跨多个网页时不猜测；兼容旧字段。
- AKTools：按提供方、具体接口、业务 params 与 Run 所属范围识别，不伪造 URL；分页参数进入实际请求快照而不是 Source ID。持久化脱敏后查询哈希和完整原始响应哈希；原始参数仍在工具审计。不同接口、业务参数或提供方不互相合并；同查询结果变化会保留两条 Evidence。

## 去重、审计与交付

Collector 在原有 ID 分配点先识别 Source，再核对 `source_id + 规范化 locator + 原文 SHA-256`。MCP 额外用裁剪前的完整响应哈希，不能让两个相同保留前缀的不同响应被合并。Workspace 以原始片段而不是 1,200 字展示截断作比较；同 Source 同位置的短片段、长片段并存。来源不足、位置不明、已有 Facts、计算凭证不作精确复用；没有推断或模糊比较。一 Run 内保留首次 Evidence 的 ID、原定位与工具谱系；后续工具结果仍指向该 ID。

工具调用仍追加自己的 ToolRecord 与原审计：调用步号、执行状态、参数（沿用脱敏）、耗时；重复不会发布新的 Evidence SSE，也不会重复入库。真实 PostgreSQL 用例验证两个调用的各自主记录、上游子记录全部保存，历史只返回一片段、同一 ID 与页码。沿用 Evidence JSONB、RunResult 装配和会话查询，不增表、不迁移、不重新编号。原始 Fact、Receipt、Claim Checker、Guard 核验规则不改。

## 前端表现

默认每个 Source 一行，可打开原始文件/网页；展开呈现各 Evidence 的独立编号、页码或表格位置、摘录和链接。正文点同一来源的两个数字标签时，仍只展示各自那条 Evidence，而不是同源全部片段。无 URL 的新版 AKTools 来源以文字展示，不生成无效链接。历史证据未带新身份标记时维持旧按 URL 行为，旧的消息 / RunResult 不回填、不覆盖。

## 变更清单

- 新增：`packages/source_meta/source_identity.py`、`tests/test_source_evidence.py`、`requirements/active/REQ-AGENT-034.md`、本报告。
- 后端：`agents/evidence_collector.py`、`agents/run_context.py`、`domain/events.py`、`infrastructure/events/persist.py`、`tools/mcp/middleware.py`、`tools/tool/file_workspace/adapter.py`，API `api/routes/conversations.py`。
- 前端：`static/assets/answer.js`、`static/index.html`（更新 asset 版本）。
- 测试：`tests/test_file_workspace.py`、`tests/test_run_completed_outbox.py`、`tests/test_answer_display.py`、`tests/test_frontend_failure_display.py`。
- 文档：`requirements/backlog.md`、`docs/service-contracts.md`。无删除文件。

## 测试

- 新增和扩展覆盖 T01–T09：真实 Workspace fixture 跨 grep / read_file，完全重复、同位置不同原文、不同页、局部/整页、同名不同字节、不同版本、不同作用域、重复审计及 SSE。
- T10–T13：原 Claim Binding 不变；原 Receipt 输入可独立复算，冲突仍拒绝；历史 JSONB 读回及未标记证据兼容；AKTools/网页/文件隔离；同一 API 保留前缀但完整响应不同不误合并。
- 浏览器专项 14 项通过，覆盖来源计数、单片段弹窗、独立页码链接、无 URL API、历史展示。
- Windows + 隔离 PostgreSQL 16：最终全量 **1,087 项通过，1 条既有 Starlette 弃用警告（68.65 秒）**。临时库停止；未使用现有服务数据库，未合并、未部署，也未重启本地服务。
- 测试采用固定文件/MCP fixtures，未重新请求真实模型或外部行情。未改已有数据、Eval 金标和证据协议。
