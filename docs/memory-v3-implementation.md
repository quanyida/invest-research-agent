# Memory V3：Anthropic 四层记忆落地实现

> 本文描述当前代码中的 V3 实现与上线步骤。V3 是增量重构：V2 表和旧 HTTP 接口暂时保留，Agent 新写入链路切换到 V3；完成数据迁移、影子验证后再删除 V2。

## 1. 目标与边界

Memory V3 将 Anthropic《The components of agent memory》的四层拆成四个职责明确的层：

| 层 | 本项目实现 | 权威数据位置 | 主要职责 |
|---|---|---|---|
| L1 Transcripts | 不落表（原先的 `transcript_refs` 已于 12-14 删除） | API Service `api_db.messages` | 原文唯一真源；记忆侧只按 `request_id` 回读，不保留任何副本或索引 |
| L2 Memory Notes | `memory_items_v3` + `memory_events_v3` | Memory DB | 原子记忆、版本、来源、置信度、有效状态和审计事件 |
| L3 Memory Representations | `knowledge_nodes_v3` / `knowledge_documents_v3` / `knowledge_edges_v3` / `knowledge_evidence_v3` | Memory DB | Wiki 式主题知识、页面版本、节点关系和证据链 |
| L4 Injected Context | `MemoryV3Repository.assemble_context()` | 不单独落表 | 每轮按任务、当前 query 和预算动态选择少量 L2/L3 内容 |

服务边界：

- API Service 仍然拥有用户消息、会话及原文。
- Agent Service 仍然拥有 Agent loop，并负责把每轮完成结果交给 Memory Service。
- Memory Service 拥有记忆数据、检索、异步抽取和 Dreaming。
- Memory Service 通过 API Service 已有的只读内部接口 `/internal/v1/messages/by-ids` 回读原文；不会把 API DB 连接串交给 Memory Service。
- Agent 的写入不再通过进程内 `asyncio.create_task()` 做 LLM 抽取。`POST /turns` 只投递持久化 `memory_extract` 作业（幂等键 `extract-turn:{request_id}`），作业运行时按 request_id 回读原文。

## 2. 数据模型

### 2.1 L1：完全交给 API Service

记忆库不保存会话记录的任何形式——既没有原文副本（`mem_turns` 已删），也没有指针表（`transcript_refs` 已删）。一轮对话的三件事：原文、轮次、会话归属，都在 `api_db.messages`；记忆侧只用 `request_id` 作为外键式引用，需要原文时走 `/internal/v1/messages/by-ids`。

代价与收益：轮次数、会话时间跨度这类统计必须回 API Service 算（`/internal/v1/conversations/{id}/stats`），多一次 HTTP；换来的是任何会话侧改动（删消息、改会话）都不需要在记忆库做二次同步，也不会出现"记忆库索引与原文不一致"。

API Service 的 `messages/by-ids` 响应带 `request_id`，供 Dreaming 将完整原文按轮次分组。L1 原文是 Dreaming 事实核验与正式引用的唯一依据。

### 2.2 L2：追加式版本，不覆盖正文

`memory_items_v3` 一行代表一个逻辑记忆的一个版本。核心字段：

- `logical_key + version`：同一用户下的逻辑记忆版本。
- `memory_type`：`user_profile`、`investment_preference`、`user_viewpoint`、`research_conclusion`、`hypothesis`、`episode`、`fact`。
- `source_kind`：`user_explicit`、`user_inferred`、`agent_generated`、`external_source`。
- `source_request` + `evidence`：来源轮次与证据。
- `confidence`、`valid_from`、`valid_until`、`status`。
- `supersedes_id`：新版本指向被替代的旧版本。

内容修正通过插入新版本完成，旧版本只更新生命周期状态，不原地改写内容。`memory_events_v3` 是追加式审计流。用户明确自述的画像/偏好不能被助手推断覆盖；相同内容会幂等去重。

### 2.3 L3：知识节点、文档版本、关系和证据

- `knowledge_nodes_v3`：稳定主题节点，如 `stock:NVDA`、`theme:AI算力`、`strategy:低估值成长`。
- `knowledge_documents_v3`：节点当前文档及历史版本，旧版本标记 `is_current=false`。
- `knowledge_edges_v3`：节点间关系，包含置信度和证据。
- `knowledge_events_v3`：知识页发布、更新、归档事件。
- `knowledge_evidence_v3`：知识文档与 L2 记忆/原始轮次之间的证据关联。

初期继续使用 PostgreSQL + pgvector，不增加 Neo4j。图关系规模和查询复杂度未达到独立图数据库的必要条件。

### 2.4 L4：每轮动态组装

`POST /v3/context` 输入 `user_id`、`tenant_id`、`query`、`task_type`、`budget`。组装顺序：

1. 少量稳定用户画像和投资偏好；
2. 当前 query 相关的 L3 页面及一跳关系；
3. 当前 query 相关的 L2 原子记忆；
4. 按字符预算裁剪，并保留来源 request_id。

L4 不把整个投资画像、所有主题页或所有历史对话全量注入。普通聊天默认 1800 字符预算；深度研究可传入更高预算。L4 只是一轮的上下文视图，不是新的事实存储。

## 3. 写入链路

```text
Agent 回答完成
   │
   └── POST Memory Service /turns
          └── memory_jobs_v3：memory_extract（request_id 幂等）
                    │
                    ▼
             V3 持久化 Worker
                    │
                    ├── API Service /internal/v1/messages/by-ids 取完整原文
                    ├── LLM 抽取结构化 L2
                    ├── Embedding
                    ├── append_memory：版本 + event 原子写入
                    └── 投递 dream_candidate
```

抽取器只处理完整原文。API 回读失败、身份缺失、LLM 失败或 embedding 失败时，作业进入重试；记忆库里没有可退化的副本，所以不存在"拿截断文本凑合抽"这条路径。

## 4. Dreaming 链路

```text
memory_events_v3（单调 event_id）
          │
          ▼
memory_jobs_v3（lease / retry / dead-letter）
          │
          ▼
Dreaming V3
   ├── 读取 dreaming_cursors_v3.last_event_id 之后的事件
   ├── 对 source_request 批量回读 L1 完整原文
   ├── LLM 核验 L2：keep / fix / retract，并处理 superseded 旧版本
   ├── fix：追加新 L2 版本；retract：写审计事件并触发页面 reconciliation
   ├── 读取已有 L3 页面，增量整合而不是每次从零生成
   ├── 生成/更新 L3 Wiki 文档、证据、关系；无有效证据的页面归档
   └── 全部成功后推进 event cursor
```

Dreaming 使用 event ID 游标，不使用 `created_at` 时间水位；不会因旧记忆被更新而漏处理，也不会因单批上限推进水位而跳过后续记录。若原文读取或 LLM 失败，游标不推进，作业按退避策略重试。作业达到最大重试次数进入 `dead`，可观测并人工补偿。

## 5. 检索链路

- L2：dense vector + trigram/关键词 + subject 精确锚点，使用 Reciprocal Rank Fusion（RRF）合并候选。
- 股票代码/主题锚点走结构化 subject 匹配，不依赖 embedding 单独召回。
- L3：文档 dense + lexical + node_key/aliases 精确匹配；命中后补充一跳关系节点。
- MCP 新增 `knowledge_search`，与 `memory_search`、`conversation_search`、`conversation_read` 分工：找原子记忆用 memory_search，找主题综合表示用 knowledge_search，引用历史原话用 conversation_read。

## 6. 数据库迁移

`003_memory_v3.sql` 在 Memory Service 启动时自动、幂等应用，只创建 V3 schema，不会自动改写/删除 V2 数据。生产首次切换时建议先启动 Memory Service 让 003 完成，再暂停 Agent 写入、执行 004，最后部署/启用 V3 Agent 写入。

完成备份后，先暂停 Agent Service 的新写入，再在 Memory DB 执行一次；确保 004 在 V3 新数据写入前完成：

```bash
set -a
source services/memory-service/.env
set +a
psql "$MEMSVC_DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f services/memory-service/sql/migrations/004_migrate_v2_to_v3.sql
```

004 会：

- 从 `mem_turns` 导入 L1 transcript references；
- 将 V2 `memories` 全量导入 V3，保留原 UUID、embedding、有效状态和历史版本顺序；
- 将 V2 `memory_pages` 导入 V3 nodes/documents；
- 将导入事件游标设到迁移完成位置，避免历史数据被当成新事件重复 Dreaming。

迁移是幂等的。旧表暂时保留，不要在第一次启动时清理。先验证用户/租户隔离、记忆数量、页面数量、检索结果和 Dreaming，再安排 V2 下线。

## 7. 必需配置

在 `services/memory-service/.env` 增加：

```dotenv
MEMSVC_API_SERVICE_URL=http://127.0.0.1:8000
MEMSVC_API_INTERNAL_TOKEN=<与 API Service 内部认证一致的 token>
```

同时需要已有配置：`MEMSVC_DATABASE_URL`、`MEMSVC_EMBEDDING_API_KEY`、`MEMSVC_LLM_BASE_URL`、`MEMSVC_LLM_API_KEY`、`MEMSVC_LLM_MODEL`。本地默认 API URL 为 `127.0.0.1:8000`；容器部署时改成 API Service 的内部 DNS 地址。若 LLM 或 L1 Reader 未配置，抽取/Dreaming 作业会失败重试，不能视为记忆链路已正常工作。`GET /health` 返回 `l1_reader_configured` 和 `memory_v3_stats` 供部署检查。

## 8. V3 接口

| 接口 | 用途 |
|---|---|
| `POST /turns` | L1 索引、transcript reference、持久化抽取作业 |
| `POST /v3/memories` | 追加式写入 L2 |
| `DELETE /v3/memories/{id}?user_id=&tenant_id=` | 逻辑撤回 L2，保留审计事件并投递 L3 reconciliation |
| `POST /v3/search` | L2 混合检索 |
| `POST /v3/context` | L4 动态上下文组装 |
| `POST /v3/knowledge` | 写入/版本化 L3 节点文档 |
| `POST /v3/dream/enqueue` | 手动投递 Dreaming 作业 |
| `GET /v3/jobs/{id}` | 查看持久化作业状态（按 user_id / tenant_id 约束） |
| MCP `knowledge_search` | 检索 L3 知识页和关系 |

## 9. 兼容与待切换项

- V2 的 `/memories`、`/search`、`/context`、`/pages` 端点与七张表已删除（见 12 节），不再有兼容读取路径。
- Agent 主写入链路是 `/turns` + `memory_extract` 持久作业；不再在 Agent 进程内异步调用 LLM 抽取。
- Agent 的 L4 注入走 `/v3/context`；MCP `memory_search` 查 V3，`knowledge_search` 查 L3。
- L1 不在记忆库留任何形式，原文权威来源只有 API DB；Dreaming 与正式引用一律走 API Service 回读。
- 消息/会话删除的跨服务级联清理需要与 API Service 的删除产品接口一起落地；当前项目该删除接口尚未形成统一契约。不要仅删除 API 消息而保留其来源记忆，正式上线前需补齐删除事件/墓碑同步与重放测试。
- V3 L3 的边目前采用一跳关系扩展，暂不做复杂图遍历；先用 LongMemEval 与项目自有投研场景评测决定是否扩展。

## 10. 上线验收

1. 新一轮聊天完成后，API `messages` 有这一轮的 request_id 与原文；记忆库不留副本。
2. `memory_jobs_v3` 中 `memory_extract` 完成，L2 条目有 source_request、source_kind、embedding 和 evidence。
3. 同一 request_id 重放不会重复写入（幂等键 `extract-turn:*`）；同一逻辑偏好被更正时产生新版本，旧版本仍可审计。
4. `knowledge_documents_v3` 有当前版本，`knowledge_evidence_v3` 能追溯到 L2/L1。
5. MCP `memory_search` 能精确召回股票代码，`knowledge_search` 能返回页面与关系，`conversation_read` 能回读完整原文。
6. Dreaming 故意制造 API/LLM 故障时 cursor 不推进；恢复后能从相同 event_id 继续。
7. 不同 user_id / tenant_id 之间不能检索或回读对方数据。
8. `memory_jobs_v3.status='dead'`、`memory_v3_stats` 和 worker 日志可用于定位失败。
9. `session_overview` 的 turn_count 来自 API `/conversations/{id}/stats`，与 `messages` 实际条数一致。

## 11. 合并时修正（2026-12-13）

外部版本合入本仓库时修了四处，均已实测：

1. `v3/dreaming.py` 归档判定：原写法 `else: remaining.append(ev)` 让失效证据也被保留，页面永远不会归档。改为「有 `memory_item_id` 且已 stale 就丢弃；只有 `request_id` 且该轮已撤回才丢弃」。
2. `v3/repository.py:advance_cursor`：`CASE WHEN %s IS NULL` 传 `None` 时 psycopg 推断不出类型，报 `could not determine data type of parameter $3`。后果是每次 dream 都失败、cursor 不前进、同一批事件反复重跑。三处 `%s` 补 `::text` 后 `dream_candidate` 转为 done，cursor 与 `memory_events_v3` 最大事件号对齐。
3. 快路 `chat_fast_path` 的 L1 提交改回后台 task，不再夹在 `done` 之前。原实现在记忆服务慢时会拖慢每轮收尾。
4. `store.py` 的 `_MEM_FILTERS` / `_TURN_FILTERS` 保留「`tenant_id` 为 NULL 的历史行也命中」的兼容写法，避免 v2 只读接口因严格匹配查不到旧数据。

已知遗留（未改，待定）：

- `memory_extract` 必然先失败一次：agent 在 `on_reply` 就提交 L1，此时助手消息还没写进 API DB，作业要等退避重试才成功（实测 attempts=2）。可在 enqueue 时给初始 `available_at = now + 8s`，或让 agent 在 persist 确认后再提交。
- `hybrid_search` / `search_knowledge` 的关键词分支用整句 `ILIKE '%query%'`，长查询基本不命中，实际召回全靠向量；embedding 一挂就全空。
- `_v3_job_worker` 单进程串行，dream（60–90 秒）会阻塞 extract。

## 12. 删除 V2 遗留表（2026-12-14）

V2 表在 V3 上线后仍被部分读取路径依赖（`session_overview` 读冻结的 `memories`、`conversation_search` 读截断的 `mem_turns`），导致同一问题两套答案。12-14 一次性删除七张表并清理全部引用代码。

被删与替换：

| 删掉 | 换成 |
|---|---|
| `mem_turns` | `transcript_refs`（只留指针，原文回 API 库读） |
| `memories` | `memory_items_v3`（`logical_key + version` 追加式） |
| `memory_pages` | `knowledge_nodes_v3` + `knowledge_documents_v3` |
| `memory_page_events` | `knowledge_events_v3` |
| `pending_jobs` | `memory_jobs_v3` |
| `dream_state` | `dreaming_cursors_v3`（event_id 游标） |
| `session_blocks` | V1 残留，代码早已无引用 |

代码侧改动：

1. `store.py` 从 1093 行压到 190 行：只剩连接池、`ping`、V3 `stats`，旧的 `add/search/get_page/list_pages/search_turns/_merge` 全部随表删除。
2. `main.py` 从 676 行压到 370 行：删掉 `/memories`、`/memories/batch`、`/memories/{id}/supersede`、`DELETE /memories/{id}`、`/pages`、`/search`、`/turns/search`、`/context`、`/tools/conversations/{id}/overview`、`/dream`；`/turns` 只写引用并排 `memory_extract`；`TurnIn` 里的 `user_text` / `assistant_text` 保留为兼容字段但不再落库。
3. `dream.py`（V2 dreaming，含 `MIN_NOTES=5` 与 IDLE 3h 那套参数互锁）整个删除，dreaming 只走 `v3/dreaming.py`。
4. MCP 六个工具：`conversation_search` 不再查记忆库，改调 API Service 新增的 `POST /internal/v1/messages/search`（按词 ILIKE 命中 + 命中词数细排）；新增 `conversation_read`（按 `request_id` 调 `/messages/by-ids` 回原文），原来文档里引用但不存在；`session_overview` 改走 `v3.conversation_overview()`；`memory_page` 去掉 V2 回落。
5. `schema.sql` 直接就是 V3 建表；`reset.sql` 先 DROP V3 再重建；新增 `migrations/005_drop_legacy_v2_tables.sql`。

删除前做了整库备份：`.pg/backup_memory_pre_v2drop.sql`（793 KB，含六张旧表的 COPY 数据）。

验证：`\dt` 只剩 11 张 V3 表；`/health` 的 `l1_reader_configured=true`；MCP 六工具逐个实测拿到数据（`conversation_search` 命中「记一下我的筛选口径…」原文，`conversation_read` 回读完整一问一答，`session_overview` 返回 15 轮 / 3 个主题 / 上次结论）；`conversation_overview()` 在真实会话上返回 15 轮、300866.SZ 等主题；真实聊天事件流仍含 `memory_context` 且 `transcript_refs` 从 26 增至 27；单测 30 项通过（`test_memory_service_api.py` 已按新契约重写，`test_memory_service_v2.py` 删除）。

新增遗留：

- `memory_extract` 仍会先失败一次（见上一节），删表不影响该问题，但删掉 `mem_turns` 后这个「等原文落库再抽」的等待变得更容易复现。

## 13. 删除 transcript_refs（2026-12-14）

上一轮删 `mem_turns` 时，L1 还留了 `transcript_refs` 做「哪一轮属于哪个会话、第几轮」的指针表。这张表也是冗余：`request_id`、`conversation_id`、`turn` 都已经在 `api_db.messages` 里，删消息时也不会同步过来。所以一并删掉，L1 在记忆库彻底归零。

删之前盘了一遍依赖，实际只有三处，全部有替代：

| 依赖点 | 原做法 | 现在 |
|---|---|---|
| `POST /turns` | 写 `transcript_refs` 再排作业 | 只排 `memory_extract`，幂等键 `extract-turn:{request_id}` 已足够 |
| `session_overview` 的轮次数 | 数 `transcript_refs` | 调 API `GET /internal/v1/conversations/{id}/stats` |
| `/health`、`v3/stats` 的行数 | 数 `transcript_refs` | 去掉该项 |

Dreaming 的「该轮已撤回」判定不在这张表上（它看 `memory_events_v3` 里 `source_request` 的 retracted 事件），所以删表不影响 L3 归档。

代码改动：

1. `v3/repository.py`：删 `add_transcript_ref`；`stats()` 去掉 `transcript_refs` 计数；`conversation_overview()` 只返回 `topics` 与 `last_conclusion`，不再算轮次。
2. `mcp_server.py`：`session_overview` 里补一次 `_api_get`，把 `turn_count` / `last_turn_at` 从 API 侧拿回来。新增 `_api_get` 辅助函数。
3. `main.py`：`/turns` 只剩 `enqueue`，`TurnIn` 去掉 `message_ids`；`user_text` / `assistant_text` / `turn` 保留为兼容字段但一律不读。
4. API Service 新增 `GET /internal/v1/conversations/{conversation_id}/stats`，返回 `turn_count`（按 `request_id` 去重）、`message_count`、首末消息时间。
5. `apply_schema()` 改为执行 `sql/schema.sql`，不再执行 `003_memory_v3.sql`——003 里还留着 `transcript_refs` 的建表语句，重放会把表建回来。
6. `schema.sql` 删掉建表与两个索引；`reset.sql` 把 `transcript_refs` 挪到"残留兜底"段；新增 `migrations/006_drop_transcript_refs.sql`。

删除前整库备份：`.pg/backup_memory_pre_transcript_drop.sql`（271 KB，含 27 条 `transcript_refs`）。

验证：`\dt` 只剩 10 张表；`/health` 的 `tables` 里没有 `transcript_refs`；`stats` 端点对 `a2130f4f` 会话返回 `turn_count=15`、`message_count=30`，与删表前 `transcript_refs` 的 15 条一致；MCP `session_overview` 返回 `turn_count=15` + 3 个主题 + 上次结论 + 知识页；`conversation_search` 仍命中并带 `matched_terms`；真实会话跑一轮后事件流含 `memory_context`，`memory_extract` 作业入队（先按老问题失败一次再重试）；单测 30 项通过。

删表后仍然存在的代价（如实记录）：

- 记忆库不再有任何「这一轮处理过没有」的记录。换成 `memory_jobs_v3.idempotency_key`，它只保证同一轮不重复抽取，查到历史作业状态要看 `memory_jobs_v3`，不再是 O(1) 的一行指针。
- `session_overview` 多一次 HTTP。API 不可达时 `turn_count` 缺失，其余字段（主题、上次结论、知识页）仍返回。
