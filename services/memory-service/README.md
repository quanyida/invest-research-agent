# memory-service

投研 Agent 的独立记忆服务。当前主写入与检索链路切换到 **Memory V3**，按 Anthropic 四层模型实现 L1 Transcripts、L2 Memory Notes、L3 Memory Representations、L4 Injected Context，并由持久化 Worker 执行抽取和 Dreaming。

完整设计、数据模型、链路、接口、迁移和验收标准见 [`docs/memory-v3-implementation.md`](../../docs/memory-v3-implementation.md)。

## 四层实现

| 层 | V3 实现 | 原则 |
|---|---|---|
| L1 | API `messages` + Memory `transcript_turns_v3` | 原文唯一真源仍在 API DB；Memory DB 保存受限检索文本、向量和来源指针，命中后按 `request_id` 回读 |
| L2 | `memory_items_v3` + `memory_events_v3` | 原子记忆、来源证据、置信度、追加式版本和审计事件 |
| L3 | `knowledge_nodes_v3`、`knowledge_documents_v3`、`knowledge_edges_v3`、`knowledge_evidence_v3` | Wiki 式主题页、文档版本、关系和证据链 |
| L4 | `POST /v3/context` | 按当前 query / task_type / budget 动态选择少量 L2/L3，不全量注入 |

## 启动

```bash
cd services/memory-service
cp .env.example .env
# 配置 Memory DB、embedding、LLM，以及 API Service 原文回读地址/令牌
python run.py
```

服务启动时自动、幂等应用当前 `sql/schema.sql`。生产现有库按部署清单顺序执行 `007`–`010` 增量迁移；不要对生产库运行 `sql/reset.sql`。

必需的 L1 原文回读配置：

```dotenv
MEMSVC_API_SERVICE_URL=http://127.0.0.1:8000
MEMSVC_API_INTERNAL_TOKEN=<与 API Service 内部认证一致的 token>
```

还需要 `MEMSVC_DATABASE_URL`、`MEMSVC_EMBEDDING_API_KEY`、`MEMSVC_LLM_BASE_URL`、`MEMSVC_LLM_API_KEY`、`MEMSVC_LLM_MODEL`。未配置 L1 Reader 或 LLM 时，持久化抽取/Dreaming 作业不能算成功。

**Windows 开发环境使用 `python run.py`，不要直接 `uvicorn memsvc.main:app`**，以确保 psycopg 异步事件循环策略正确。

## V3 HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/turns` | 投递持久化 `turn_index` 与 `memory_extract` 作业；索引内容由 worker 回读 API 原文生成 |
| POST | `/v3/transcripts/search` | L1 向量 + 关键词 turn 检索，返回 request_id 供原文回读 |
| POST | `/v3/memories` | 追加式写入 L2 |
| DELETE | `/v3/memories/{id}?user_id=&tenant_id=` | 撤回 L2，保留审计事件并触发 L3 reconciliation |
| POST | `/v3/search` | L2 dense + lexical + exact subject 混合检索 |
| POST | `/v3/context` | L4 动态上下文组装 |
| POST | `/v3/knowledge` | 创建/版本化 L3 知识文档 |
| POST | `/v3/dream/enqueue?user_id=&tenant_id=` | 手动投递 Dreaming 作业 |
| GET | `/v3/jobs/{id}?user_id=&tenant_id=` | 查看持久化作业状态 |
| GET | `/health` | 服务状态、L1 Reader 配置状态、V3 计数 |

MCP 工具：`memory_search`、`knowledge_search`、`conversation_search`、`session_overview`、兼容工具 `memory_page`。`conversation_read` 在 Memory MCP 实现，通过 API Service 内部只读接口读取完整原文。

## 数据迁移

当前启动应用 `sql/schema.sql`；生产增量升级需按序执行 `007_transcript_turns_v3.sql` 至 `010_tenant_scoped_memory_versions.sql`。本次不回填旧轮次，新增轮次经 `/turns` 异步建立索引。迁移前的数据预检、发布步骤和验收见 [`docs/记忆服务优化-部署操作清单.md`](../../docs/记忆服务优化-部署操作清单.md)。

## 兼容说明

- 存量 V3 库必须先迁移。回滚步骤见[交接文档](../../docs/记忆服务优化-开发交接.md)。
- Agent 新写入流程为 `/turns` → `memory_jobs_v3.memory_extract` + `turn_index`。L2 事件在 30 分钟静默窗口后进入 Dreaming，每批按 cursor 处理；不在抽取写入时直接触发整理。
- V3 job 使用 lease、重试和 `dead` 状态；Dreaming 以 `event_id` 游标推进，失败不推进游标。
- 消息/会话删除的跨服务级联清理仍需和 API Service 删除契约一起落地，详见完整设计文档中的待切换项。生产正式全量切换前必须补齐。

### L4 注入预算

参考 Anthropic [The components of agent memory](https://www.anthropic.com/research/components-of-agent-memory) 中关于保持注入层精简、按需读取下层内容的建议。以下阈值是本项目的初始取值。

- 画像单独预载，最多 3 条，条目合计不超过预算的四分之一且最多 450 字符。空查询仅预载画像。
- 有查询时，先在混合检索中排除画像和投资偏好，再按任务排序。每轮依次尝试放入完整记忆（含来源）、知识页标题和键、画像。过长的条目跳过，继续尝试下一条。最多保留 8 条记忆、4 个页面入口。
- 剩余空间用于摘要和关联标题。需要细节时按 node_key 读取知识页，引用原话前按 source_request 回查 L1。预算按字符计算，包含标题和分隔符。counts 表示实际注入条数，之前表示候选数。
