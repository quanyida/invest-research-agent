# memory-service

投研 Agent 的记忆服务。按 Anthropic《The components of agent memory》的四层组织：

| 层 | 落点 | 写什么 | 谁写 |
|---|---|---|---|
| L1 transcript 索引 | `mem_turns` | 每轮的原话截断副本 + `request_id` 指针 | Agent 侧每轮写，不调 LLM |
| L2 notes | `memories` | 一句一个原子事实，自带主语与「为什么记」 | Agent 侧抽取 |
| L3 页 | `memory_pages` + `memory_page_events` | 一个主题的**当前状态**，不是 wiki | dreaming 重写 |
| L4 注入层 | 不落表 | 画像 + 页索引 + 最近结论，≤840 字 | `/context` 现拼 |

原文的权威副本始终在 `api_db.messages`；L1 只是检索索引，命中后拿 `request_id` 回 api-service 取全文。

## 启动

```bash
# 1. SSH 隧道（库在阿里云，5432 不对外）
ssh -N -L 55433:127.0.0.1:5432 root@8.163.5.209

# 2. 配置：cp .env.example .env，填库密码、embedding key、LLM key

# 3. 建表（首次或彻底重建）
psql -h 127.0.0.1 -p 55433 -U invest_agent -d memory -f sql/reset.sql   # 破坏性
psql -h 127.0.0.1 -p 55433 -U invest_agent -d memory -f sql/schema.sql

# 4. 起服务（8765 HTTP + 8766 MCP 同进程）
python run.py
```

**不要用 `uvicorn memsvc.main:app` 直接启动**：Windows 上 psycopg 的异步模式必须在 `SelectorEventLoop`，uvicorn 默认建 `ProactorEventLoop`，startup 阶段会抛 `InterfaceError`。`run.py` 先设策略再交给 uvicorn。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 连通性、模型、dream 开关、各表行数 |
| POST | `/turns` | 写一轮索引，立即返回；向量由 worker 补 |
| POST | `/memories` | 写一条 notes；重复命中返回已有 id |
| POST | `/memories/batch` | 批量写，最多 100 条 |
| POST | `/search` | notes 检索（向量 + 关键词） |
| POST | `/turns/search` | 轮次检索，返回 `request_id` |
| GET | `/context?user_id=&budget=` | L4 注入文本 |
| GET | `/pages` / `/pages/{page_key}` | 列页 / 读页 |
| POST | `/pages` | 手写一页（dreaming 也走这个） |
| GET | `/tools/conversations/{id}/overview` | 会话集合事实 |
| POST | `/dream?user_id=` | 手动整理；不带 user_id 跑一批 |

MCP（8766，同一进程）：`memory_search`、`conversation_search`、`session_overview`、`memory_page`。
身份不进模型视野，全部从请求头 `x-user-id` / `x-tenant-id` / `x-conversation-id` 取。

### 写一条 notes

```json
POST /memories
{
  "user_id": "4e2dae59-...",
  "conversation_id": "0b6f...",
  "kind": "viewpoint",
  "topic": "NVDA",
  "dimension": "valuation",
  "stance": "bearish",
  "content": "用户认为英伟达当前估值偏高",
  "reason": "用户自述「涨太多了，估值撑不住」",
  "source": "user_explicit",
  "source_request": "6a1c..." 
}
```

返回 `action`：

| action | 含义 |
|---|---|
| `insert` | 新记忆，没有可比的旧条 |
| `supersede` | 同 `kind + topic + dimension` 的活跃旧条已失效，`superseded` 是旧 id 列表 |
| `dedupe` | 与已有记录余弦 ≥ `dedupe_threshold`（默认 0.95），`id` 是旧记录 |

`topic` 是"同一件事"的判定键：`NVDA`、`光模块`、`筛选条件`。代码类自动大写。
`dimension` 让同一标的的不同维度并存（长期看好 ≠ 当前估值贵），这也是不合并维度的原因。

**没有 `topic` 就没有"同一件事"**：只能追加，永不覆盖。所以抽取时能给出锚点就要给。

### 查

```json
POST /search
{ "user_id": "...", "query": "英伟达还能不能拿", "top_k": 5, "kinds": ["viewpoint"], "topic": "NVDA" }
```

向量序为主，关键词命中只在向量候选不足 `top_k` 时补位。等权 RRF 在 LongMemEval 上把
recall@1 从 0.48 打到 0.16，所以关键词不参与排序竞争，只兜底。
内容归一后重复的条目会被去掉——同一件事同时存在于 `profile` 和 `fact` 时，不要复读两遍。

## dreaming

`memsvc/dream.py`，离线跑，不改在线路径：

1. 取上次水位之后的新 notes，连同它们的 `source_request` 对应的轮次原文
2. 一次 LLM 调用：原文否证的 → 改或删；没被否证的 → 保持（"原文没提到"不等于错）
3. 同一主题跨会话的结论 → 重写成一页，正文 ≤600 字
4. 推进 `dream_state` 水位

触发：每天 `MEMSVC_DREAM_HOUR`（默认 03:00）跑批，同时满足三个门——新增 notes ≥5、
距该用户最后一条消息 ≥3 小时、全局串行。`POST /dream?user_id=` 可手动触发单个用户。

不做 wiki、不建页间链接：文章里 wiki 在纯文本语料上会长成原文的 1.77 倍，而且模型没有
可点开的导航工具，链接只会变成死指针。页的用途是"一次拿全的当前状态"。

## 作业队列

`pending_jobs` 三个字段决定行为：`status`（pending/running/done/failed）、`attempts`、`next_run_at`。

- 进程内不再用 `create_task` 承载写入：一重启就丢。
- 启动时把上次残留的 `running` 放回 `pending`（`requeue_orphans`）。
- 同一 `request_id` 的同类作业在途时唯一索引冲突、静默跳过。
- 失败退避 60 秒，三次后置 `failed`，不再重试。

当前只有两类作业：`turn_embed`（补轮次向量）、`dream`（异步整理）。

## 与 v1 的差别

| v1 | v2 | 原因 |
|---|---|---|
| `session_blocks` 每 4 轮写一块摘要 | `mem_turns` 每轮一行原文截断副本 | 摘要每 N 轮一次 LLM、两个请求合成一块，检索定位不到某一轮 |
| `memories` 17 列 + jsonb `metadata` 装 ticker/dimension/sentiment | `topic` / `dimension` / `stance` 三个单义列 | jsonb 当过滤键，索引是表达式、脏键静默失效 |
| `manager.py` 用代码判冲突 | 同 `topic + dimension` 直接取代 | 语义判断交给写它的那个 LLM，代码只做键匹配 |
| 无注入层 | `/context` 现拼 ≤840 字 | 文章：注入层要小，细节往下推 |
| 进程内 `create_task` | `pending_jobs` | 重启不丢 |

v1 的迁移脚本留在 `sql/legacy_v1/`，仅作参考，不要在新库上执行。

## 当前限制

1. **页不建向量索引**。页靠 `page_key` 取，不参与语义检索；如果后面出现"想不起来 key"的
   场景，再给 `body` 补 gin，而不是 HNSW。
2. **dreaming 一次只调一次 LLM**。notes 多时 prompt 会变长，`max_notes` 默认 60，超出留给下一轮。
3. **关键词不是分词器**。中文按双字切片 + 停用表，够捞代码与专有名词。
4. **`sql/legacy_v1/` 与 `scripts/eval_longmemeval*.py` 是 v1 遗留**，改接口后未同步，跑之前先看代码。
