# memory-service

投研 Agent 的独立记忆服务。当前主写入与检索链路切换到 **Memory V3**，按 Anthropic 四层模型实现 L1 Transcripts、L2 Memory Notes、L3 Memory Representations、L4 Injected Context，并由持久化 Worker 执行抽取和 Dreaming。

完整设计、数据模型、链路、接口、迁移和验收标准见 [`docs/memory-v3-implementation.md`](../../docs/memory-v3-implementation.md)。

## 四层实现

| 层 | V3 实现 | 原则 |
|---|---|---|
| L1 | 不落表 | API Service `api_db.messages` 是原文与轮次的唯一真源；记忆库不保存任何副本或指针，只按 `request_id` 回读 |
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

服务启动时自动、幂等应用 `sql/migrations/003_memory_v3.sql`。不要对生产库运行 `sql/reset.sql`。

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
| POST | `/turns` | L1 指针/索引写入，并投递持久化 `memory_extract` 作业 |
| POST | `/v3/memories` | 追加式写入 L2 |
| DELETE | `/v3/memories/{id}?user_id=&tenant_id=` | 撤回 L2，保留审计事件并触发 L3 reconciliation |
| POST | `/v3/search` | L2 dense + lexical + exact subject 混合检索 |
| POST | `/v3/context` | L4 动态上下文组装 |
| POST | `/v3/knowledge` | 创建/版本化 L3 知识文档 |
| POST | `/v3/dream/enqueue?user_id=&tenant_id=` | 手动投递 Dreaming 作业 |
| GET | `/v3/jobs/{id}?user_id=&tenant_id=` | 查看持久化作业状态 |
| GET | `/health` | 服务状态、L1 Reader 配置状态、V3 计数 |

MCP 工具：`memory_search`、`knowledge_search`、`conversation_search`、`session_overview`、兼容工具 `memory_page`。`conversation_read` 在 Agent Service 本地实现，通过 API Service 内部只读接口读取完整原文。

## 数据迁移

1. 备份 Memory DB，并暂停 Agent Service 的新写入。
2. 确认 003 schema 已应用（服务启动会自动应用）。
3. 在 V3 新写入启用前执行一次幂等数据迁移：

```bash
set -a
source services/memory-service/.env
set +a
psql "$MEMSVC_DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f services/memory-service/sql/migrations/004_migrate_v2_to_v3.sql
```

004 保留 V2 L2 历史、embedding、V2 页面和 L1 request_id 指针。V2 表/接口暂不删除，完成检索影子验证后再安排清理。

## 兼容说明

- V2 `/memories`、`/search`、`/context`、`/pages` 和旧表暂时保留，供旧脚本和回滚使用。
- Agent 新写入流程为 `/turns` → `memory_jobs_v3.memory_extract` → L2 V3 → Dreaming；不再用 Agent 进程内 `asyncio.create_task()` 承载 LLM 抽取。
- V3 job 使用 lease、重试和 `dead` 状态；Dreaming 以 `event_id` 游标推进，失败不推进游标。
- 消息/会话删除的跨服务级联清理仍需和 API Service 删除契约一起落地，详见完整设计文档中的待切换项。生产正式全量切换前必须补齐。

### L4 注入预算

参考 Anthropic [The components of agent memory](https://www.anthropic.com/research/components-of-agent-memory) 中关于保持注入层精简、按需读取下层内容的建议。以下阈值是本项目的初始取值。

- 画像单独预载，最多 3 条，条目合计不超过预算的四分之一且最多 450 字符。空查询仅预载画像。
- 有查询时，先在混合检索中排除画像和投资偏好，再按任务排序。每轮依次尝试放入完整记忆（含来源）、知识页标题和键、画像。过长的条目跳过，继续尝试下一条。最多保留 8 条记忆、4 个页面入口。
- 剩余空间用于摘要和关联标题。需要细节时按 node_key 读取知识页，引用原话前按 source_request 回查 L1。预算按字符计算，包含标题和分隔符。counts 表示实际注入条数，之前表示候选数。
