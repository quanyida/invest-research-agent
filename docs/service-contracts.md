# 服务间契约（Agent 内部 HTTP API）

> 状态：阶段 5。API Service 通过 `AgentClient`（`api_service/clients/agent_client/client.py`）调用 Agent Service；
> Agent 运行在独立进程并只连接 `invest_agent`，API 只连接 `invest_api`，两侧不共享 ORM / Session / 表。
> 所有请求必须携带 `X-Internal-Token`，并用 `X-Tenant-Id` / `X-User-Id` 透传租户与用户；
> 请求体里的 `tenant_id`/`user_id` 必须与请求头一致，否则 403。

## 鉴权与错误码

| HTTP | code | 场景 |
|---|---|---|
| 401 | `UNAUTHORIZED` | 缺少或错误的 `X-Internal-Token` |
| 400 | `BAD_SCOPE` | 缺少或非法的租户/用户头 |
| 400 | `BAD_CURSOR` | 历史导出游标不属于该会话 |
| 403 | `SCOPE_MISMATCH` | 请求头与请求体的租户/用户不一致 |
| 400 | `IDEMPOTENCY_MISMATCH` | `Idempotency-Key` 与 `request_id` 不一致 |
| 409 | `CONVERSATION_BUSY` | 同会话已有活跃 run（`chat_runs_one_active`） |
| 409 | `RUN_CREATION_NOT_ALLOWED` | 当前消息状态不允许按指定原因新建 run |
| 404 | `NOT_FOUND` | run/message 不存在或不属于当前租户 |

## 一、端点

### 创建 Chat / Research Run

`POST /internal/v1/chat-runs`
`POST /internal/v1/research-runs`

请求头：`Idempotency-Key: <request_id>`（必须与请求体的 `request_id` 相同）。

```json
{
  "tenant_id": "uuid",
  "user_id": "uuid",
  "conversation_id": "uuid",
  "message_id": "uuid",
  "request_id": "uuid",
  "creation_reason": "new_turn|regenerate|user_retry",
  "question": "string",
  "turn": 3,
  "client_request_id": "string|null"
}
```

- `run_id` 由 Agent Service 在入队时生成，只存在于 Agent DB；API 和前端不生成、保存或传递它。
- 同一 `request_id` 再次提交返回既有 run（`idempotent=true`），不会重复入队。
- `creation_reason=new_turn` 仅用于尚无 run 的新消息（新问题、编辑追加、继续对话）；
  `user_retry` 仅用于失败/取消后的用户主动重试；`regenerate` 仅用于完整回答后的重新生成。
- Worker 自动重试只复用原 run 并增加 `attempt`；执行异常只写失败终态；SSE 重连只回放，均不调用创建接口。
- 一条 `message_id` 可以对应多个 run；API 只按消息查询最新一次尝试。
- 不传历史消息：Agent 每轮通过 API 内部历史导出接口拉最近 N 轮，服务端不保存会话快照。
- `turn` 与 `question` 一并写入 `chat_runs`，Worker 起跑时不再回查 `messages`。

返回：

```json
{"message_id":"uuid","status":"queued","idempotent":false}
```

### 按消息查最新 Run

`GET /internal/v1/runs/by-message/{message_id}` —— 返回最新一次尝试；不存在时 404。
API 会话列表用它判断 pending 消息是否还有对应任务。

### 批量查询证据

`GET /internal/v1/evidence?message_ids=<uuid,uuid,...>`

- `message_ids` 为逗号分隔的 UUID；非法 UUID 返回 `400 BAD_MESSAGE_ID`。
- 只返回当前租户/用户可见的证据，按 `(message_id, seq)` 组织。
- 供 API 渲染历史消息引用，不暴露 Agent 执行明细。

```json
{"items":[{"id":"uuid","message_id":"uuid","seq":1,"tool":"web_search",
           "server":"tavily","args":{},"fetched_at":"2026-01-01T12:00:00Z",
           "payload":{},"channel":"web","source_title":"...","source_url":"..."}]}
```

### 查询最终结果

`GET /internal/v1/runs/by-message/{message_id}/result`

```json
{"run_id":"uuid","request_id":"uuid","status":"queued|running|done|failed|cancelled",
 "answer":"完整正文（含引用标记）",
 "message_id":"uuid","run_type":"chat|research",
 "usage":{"tool_calls":6,"llm_calls":4,"prompt_tokens":1200,
           "completion_tokens":800,"elapsed_ms":42000},
 "meta":{},"turn":3,"artifact_id":null,"error":null,
 "result_ready":true}
```

- 结果来自 Agent DB 的 `chat_runs + run_results`，按 `message_id` 选取最新 run，不再读 API 侧 `messages`。
- API 写回前校验结果中的 `request_id` 与消息当前 `request_id` 一致，旧 attempt 的迟到结果不能覆盖新重试。
- `result_ready=false`：run 已到终态但 `run_results` 尚未写入；此时 `answer` 为空，
  API 只能把 `queued` 推进到 `running`，不能把消息标成完成。
- 正常交付统一为 `done`。未完成、超时为 `failed`，用户取消为 `cancelled`。
  `meta.answer_quality` 为 normal、partial、unverified 或 insufficient_evidence，
  `meta.quality_issues` 保留各项原因。normal 仅表示未发现明确问题。
- 用户取消调用 `POST /api/v1/messages/{message_id}/cancel?request_id=...`，由 API 转发至同作用域的 `POST /internal/v1/runs/by-message/{message_id}/cancel`。仅 queued/running 且请求号匹配可取消，过期请求返回 409。
- SSE 的 verify 携带同一诊断，局部修正时先发 delta_reset 和定稿 delta，以 done.answer 为准。
- 新 Run 的 `meta.verify.calculation_checks` 仅诊断正文实际引用的计算凭证，按引用出现顺序记录 `evidence_id`、`receipt_verified`、`status`、`issues`；有效凭证携带 `receipt_id`、`operation`、`expected`、`expected_unit`，明确识别金额时另有 `actual`、`actual_unit`。状态：`recomputed`（凭证授权、复算及局部数值一致；不是语义支持判定）、`mismatch`、`conflict`、`invalid_receipt`、`unverified`（范围/单位/数值不明确）。无凭证引用时为空数组；普通事实不触发自动核验。显式算式仍走原有本地复算。
- 计算证据的 `evidence_type=calculation_receipt`，`calculation_receipt` 包含 Run、版本、操作、公式、输入快照和来源、哈希、结果、舍入规则。历史消息接口返回相同证据引用和凭证；SSE 在成功事务提交后才发布凭证。该类型不计入独立原始来源数。
- 新 Run 不再生成 `meta.verify.claims` 或 `claim_checks`，也不再以普通数字未核验降低答案质量。引用 ID 存在性、无效引用清理、资料缺失及执行边界仍照常检查；`number_count` 为旧契约兼容字段（新 Run 为 0）。旧 Run 的原始历史元数据原样保留，离线 Self-Verification Eval 仍独立执行原强规则。

### 订阅事件（SSE）

`GET /internal/v1/runs/by-message/{message_id}/events?after_seq=0`

- 只订阅该消息最新一次 run；不会把同一消息多个 run 的 delta/done 混在一起。
- `text/event-stream`；首帧 `meta`，随后按 `session_events.id` 升序输出。
- 每帧带 `id:` 作为游标；支持 `Last-Event-ID` 与 `after_seq`（取较大值）。
- 历史 `chat` run 且游标为 0 时，只回放最后一条 `snapshot` 及其后事件；新 run 没有
  snapshot，从 0 开始按 delta 回放。
- 终态 `done`/`error` 后关流；`EVENT_TAIL_TIMEOUT_SECONDS` 到点也会关流，
  由前端带 `Last-Event-ID` 重连续看。
- 追尾等待优先由 PostgreSQL `LISTEN run_events` 唤醒（事件插入提交时触发器只通知
  `run_id`）；通知缺失或 LISTEN 断开时按 `EVENT_POLL_FALLBACK_SECONDS`（默认 1s）
  回表轮询，事件完整性不依赖通知。

### 研究报告

`GET /internal/v1/reports/{artifact_id}` —— **尚未实现**。当前代码库没有 report/artifact
表，阶段 2/后续建表后再补契约，不提前伪造接口。

## 二、API Service 内部接口（Agent -> API）

### 导出已完成历史

`GET /internal/v1/conversations/{conversation_id}/history`

Agent 每轮开始前调用一次，取最近 N 轮拼上下文；失败则回退到随 run 下发的那几条历史。

请求头：

- `X-Internal-Token: <AGENT_INTERNAL_TOKEN>`
- `X-Tenant-Id: <tenant_id>`
- `X-User-Id: <user_id>`

查询参数：

| 参数 | 说明 |
|---|---|
| `after_message_id` | 可选，上一页最后一条消息 ID；按 `(created_at, role, id)` 稳定游标继续 |
| `exclude_request_id` | 可选，排除当前轮请求，避免把正在执行的 turn 当历史 |
| `limit` | 默认 200，范围 1..500 |

只返回 `role in ('user','assistant')` 且 `status = 'done'` 的消息，按
`created_at, role(user 在前), id` 升序。游标不属于该会话时返回 `400 BAD_CURSOR`。

```json
{
  "items": [
    {"message_id":"uuid","role":"user","content":"Q1","status":"done",
     "turn":null,"created_at":"2026-01-01T12:00:00Z"},
    {"message_id":"uuid","role":"assistant","content":"A1","status":"done",
     "turn":1,"created_at":"2026-01-01T12:00:01Z"}
  ],
  "next_after_message_id": "uuid|null",
  "has_more": false
}
```

## 三、幂等与对账

- 创建 run：`request_id` 唯一 + `Idempotency-Key`；HTTP 超时后可用同一键重试。
- 结果查询：按 `message_id` 可重复读取最新尝试；Agent 完成而 API 暂不可用时结果不丢。
- 最终回答：Agent 只写 `run_results`；API 按 `message_id` 查询，并校验 `request_id` 后幂等回填 `messages`，
  重复回填返回 False，`usage_daily` 只在消息真正推进时累加一次。
- 失败态：`failed` / `error` / `cancelled` 走统一失败 payload，保留 `run_type` 等展示元数据；
  公开输出过滤历史 Run ID，用户可从消息级 SSE 回放已生成的部分。
- 对账补偿：API 启动 `_reconcile_loop()`，默认每 30s 调用 **API DB 本地函数**
  `pending_reconcile_messages()`（`infra/sql/api/007_reconcile.sql`）扫描未终态消息，再通过
  `pending_orphan_messages()`（`infra/sql/api/010_orphan_reconcile.sql`）检查超时 running 消息。
  两个函数 owner 均为 `invest_auth`，仅授予 `invest_api`；Agent 不可用或 Run 仍存在时跳过，
  只有 Agent 确认 Run 不存在才标记 `CHAT_ORPHANED`。GET 与 SSE 读路径不触发对账。
- 状态写入：助手 Message 的 `status` / `submission_status` 统一经
  `application/services/message_state.py` 应用，`domain/message_status.py` 只做纯状态转换；
  所有异步写回都校验 `request_id`，旧 attempt 的迟到事件不能覆盖新 attempt。

## 四、边界规则

- API Service 不 import Agent 业务模块；Agent Service 不 import API 业务模块。
- 只共享 `packages/contracts`（DTO / SSE 帧），其中不含 DB / ORM / 业务逻辑。
- 任一服务重启不破坏另一服务数据：结果按 `message_id` 可回拉，SSE 断开不影响后台执行。
## REQ-AGENT-001 内部只读召回

Memory Service 在 8765 接收 POST JSON，均由服务端注入 user_id、tenant_id。仅限服务内网，沿用 /v3/context 与 /turns。无 8766 监听。

| 路径 | 输入 | 结果 |
|---|---|---|
| /v3/search | query，可选 kinds、topic、sources、time_from、time_to、top_k | count、hits |
| /v3/knowledge/search | query、top_k | count、pages |
| /v3/knowledge/page | page_key，省略时列目录 | count、pages |
| /v3/session/overview | 当前 conversation_id | topics、last_conclusion、knowledge_pages、可用的会话统计与标的、stock_mention_scan_complete |

API Service 的 /internal/v1/messages/search 与 /internal/v1/messages/by-ids 仍使用 x-internal-token、x-tenant-id、x-user-id。默认仅搜索当前会话，明确 scope=all 仅移除会话范围，不解除用户与租户约束。

### Source 归属与 Evidence 引用（REQ-AGENT-034）

`citation_id` / Evidence ID 指向原有证据片段；`source_identity_version: 1` 配合 `source_id` 只表示归属，不代表独立信源或结论已核验。`source_type` 为 `file / web / api`，另有 `source_document_title / source_document_url`；文件携带 `file_sha256 / file_version / file_location`，API 携带 provider、interface、query/snapshot SHA-256，不生成伪链接。原始 `source_url` 仍可保留页码。新字段经 SSE 和 Evidence JSONB 历史返回；无版本标识的历史记录仍按既有 URL 行为显示，无回填或迁移。

Run 内同来源、同 locator、同原始内容复用先出现的 Evidence ID，不改变后续调用审计；仅有相似文本、不同位置、不同版本或不同来源均不合并。保留既有 Fact/Receipt 行为与 publisher 独立来源统计。

### Evidence 的展示协议（REQ-AGENT-035）

`presentation` 可选，仅用于参考资料和引用弹窗，类型为 `article / document / table / text / json`。表格含 `columns: [{key,label}]`、`rows: (string|null)[][]` 与 `total_rows / returned_rows / displayed_rows / total_columns / truncated`。预览保存 JSON 数字原始字符，不做单位推断或换算。宽表可滚动。

AKTools 预览在原始 MCP 返回仍在内存时生成。同一预览随 Evidence SSE 和历史 JSONB 传递；失败降级，旧证据不回填。完整 MCP 返回单独保存在本轮 Evidence JSONB 的 `source_raw_json`，不会随 SSE 或历史列表发送。它不是全量上游数据的承诺，因为请求可能分页。模型文本原限长与引用、核验、计算输入规则保持不变。

### 金融数据中台结构化证据来源链接

业务来源包的 `source.source_url` 是可选的本次查询主体页面，而不是 AKShare 目录示例目标地址；仅当中台验证主体和路由后返回 `source.source_link_kind = "query_subject"`。Agent MCP adapter 通过 `source_link_kind` 传递到 Evidence，SSE、Evidence JSONB 和历史 API 共用该契约。不提供标记的旧中台结构化 AKShare URL 不应作为证据来源点击目标（包括旧 `source_items` URL）；历史公共投影和前端过滤均不改变原始持久化的证据、ID、引用、事实或数据表。新证据的查询主体链接只意味着该供应商对应公司的页面，不意味着实时页面与历史 API 快照完全一致。无可验证 URL 时仍显示数据来源名称、接口及表格。PDF、XLSX 等文档和网页搜索的真实来源 URL 与页码定位不受影响。

### 金融业务 Skill Script 契约（REQ-AGENT-039）

run_financial_skill(requests=[{skill,script,params}])，每项须先实际成功读取已部署Skill，固定Schema校验；不新增Agent业务API/DB，不向模型暴露中台原生结构化业务MCP工具；旧通用get_data已移除。每项返回status、records（values/labels/citation/evidence_id/scope）、evidence_ids、issues、complete/display_truncated；原始Evidence JSONB不变。meta.financial_script_runtime记录实际激活、Script、底层接口、审计step和Evidence ID及真实Usage。历史RunResult和SSE、Evidence、ClaimChecker、Receipt兼容。[业务脚本](financial-skill-scripts.md)。

### 金融中台业务查询边界（REQ-AGENT-040）

中台 MCP 41 个端点，37 个结构化业务查询采用 business_query_v1 的 result/parts/reads；Agent 可按运行配置使用原生投资数据 MCP；本地当前使用 41 个原生 MCP 端点（旧 Skill Script 入口为未启用的兼容模式），由同一生成契约构造白名单，source_ref/source_row_index 在 Run 内绑定真实 Evidence ID。旧底层透传及 Agent 业务转换文件移除。MCP Schema 按精确 View 和供应商分支公开 oneOf/anyOf 参数契约，服务端使用相同声明校验并保留实际业务校验；不改变 RunResult 或证据契约。统一日周月线、分钟、板块、成交、公司财报及参考/结算汇率的业务参数，具体源选择与转换在中台；原始源缓存与分页、字段投影解耦；历史证据存实际原始片段及来源快照摘要。详见 [中台契约](../services/investment-data-platform/docs/api-reference.md)。

### Evidence 原始字段与 Calculation Receipt v2

- DSH business_query_v1 返回完整的被选原始行/列投影与 source_row_indices、source metadata；Agent 保存 source_raw_json 和 SHA256。可验证源在 meta.numeric_schema 声明原始列名、指标、单位、主体/代码列、报告期及 scope。只有 DSH 治理层标记 source_verification_contract=dsh_numeric_v1 的 Evidence 才用于确定性校验；没有明确契约时仍可引用 Evidence，但不得判 sourced 或作为计算输入。
- calculate_evidence 的 inputs 和 weights（加权时）均为 {evidence_id, field_path: "原始列名"（兼容 "data.rows.原始列名"）, row_index: 原始 source_row_index}，不得传数值、跨 Run 编号或派生凭证。工具入口将精确原始列名规范化为 data.rows.原始列名，再由原有校验器解析；Receipt v2 的规范化路径、Run、成功 ToolRecord、原始数据 SHA256、范围、表达式和 Decimal 结果保持不变。
- 交付事务会重新读取原 Evidence 独立复算，失败/失去 Worker 所有权不交付有效凭证。历史 UI 继续收到 presentation、Evidence ID、来源链接及 Receipt；内部 read_run_evidence_for_replay 在租户/用户/Run 范围读取原始投影和真实 tool_calls 授权供复核，不把完整快照放入 SSE。
- 历史数据库 facts 列及旧版凭证作为存量归档保留；v2 运行时不读、不写、不重新分配它们，也不把 v1 凭证误标为经 v2 验证。旧记录如仅含已退役 Fact ID，不承诺 v2 独立复算。

### Evidence 计算可用性与不可恢复错误

原始来源无可信 numeric_schema 时仍可引用和展示；模型响应中的 calculation_eligible_evidence_ids 标明哪些 Evidence 声明了可核验字段。calculate_evidence 返回 CALCULATION_INVALID 的结构化 reason / retryable；无足够可信原始输入时立即阻断，存在可核验输入时允许一次修正。首次推理及后续每轮在不足两个可核验数值单元格，或连续两次校验失败且证据集未变时，基于 AgentScope 2.0.12 on_model_call 暂时省略该计算工具 schema，而非删除注册或修改 Agent Loop。后续新的已授权数值证据恢复可用，成功计算重置连续失败次数；没有 schema 的新证据、失败重试或计算凭证本身不恢复。旧工具调用审计保留，任何旧调用也不能绕过阻断。其他工具不受影响。
