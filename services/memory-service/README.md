# memory-service

投研 Agent 的长期记忆服务。核心只有两个动作：**写入** 和 **检索**。

存储用阿里云上的 PostgreSQL 16 + pgvector，向量来自硅基流动的 `BAAI/bge-m3`（1024 维）。

## 启动

```bash
# 1. 先确保 SSH 隧道通（库在阿里云，5432 不对外）
ssh -N -L 55433:127.0.0.1:5432 root@<你的服务器>

# 2. 配置
cp .env.example .env   # 填数据库密码和 embedding key

# 3. 建表（首次）
psql -h 127.0.0.1 -p 55433 -U invest_agent -d invest_agent -f sql/schema.sql

# 4. 起服务
python run.py
```

**不要用 `uvicorn memsvc.main:app` 直接启动。** Windows 上 psycopg 的异步模式必须跑在 `SelectorEventLoop`，而 uvicorn 默认建 `ProactorEventLoop`，会在 startup 阶段抛 `InterfaceError`。`run.py` 先设好事件循环策略再交给 uvicorn。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 连通性 + 当前模型 |
| POST | `/memories` | 写一条，命中近重复时返回已有记录 |
| POST | `/memories/batch` | 批量写，最多 100 条 |
| POST | `/search` | 语义检索 |
| POST | `/memories/{id}/supersede` | 标记旧记忆失效，指向新记录 |
| DELETE | `/memories/{id}?user_id=` | 软删除 |

### 写

```json
POST /memories
{
  "user_id": "4e2dae59-4188-42ba-bdb6-8dc93d6b88f9",
  "tenant_id": "a33235dd-...",
  "content": "用户认为英伟达当前估值偏高",
  "kind": "viewpoint",
  "dimension": "valuation",
  "source": "user_explicit",
  "agent_id": "research-agent",
  "metadata": {"ticker": "NVDA", "sentiment": "bearish", "time_horizon": "2Y"},
  "importance": 0.8,
  "event_time": "2026-12-08T00:00:00+08:00",
  "dedupe_threshold": 0.95,
  "conflict_policy": "auto"
}
```

返回里带 `action`，取值 `insert / supersede / dedupe / drop`：

| action | 含义 |
|---|---|
| `insert` | 新记忆 |
| `supersede` | 同实体同维度的旧判断已失效，`superseded` 里是旧 id |
| `dedupe` | 与已有记录几乎重复（余弦 ≥ `dedupe_threshold`），`id` 返回旧记录 |
| `drop` | 判定不该写（如 `agent_generated` 想写观点、重要性低于阈值） |

`dedupe_threshold` 传 `null` 关闭去重；`conflict_policy="append"` 关闭冲突覆盖、只追加。

### 查

```json
POST /search
{
  "user_id": "4e2dae59-...",
  "tenant_id": "a33235dd-...",
  "query": "英伟达后面还能涨吗",
  "top_k": 5,
  "kinds": ["viewpoint", "fact"],
  "ticker": "NVDA",
  "source": "user_explicit",
  "time_from": "2026-01-01T00:00:00+08:00",
  "min_score": 0.45,
  "over_fetch": 3
}
```

检索是两路融合：向量（cosine）+ 关键词（`content ILIKE` 多个词元），用 RRF 合成名次分，
再叠加 `重要性` 与 `按类型的时间衰减`（`profile` 不衰减，`viewpoint` 半衰期 180 天）。
`min_score` 只作用于纯向量命中，关键词精确命中的记忆不会被它筛掉。

返回按 `score` 降序，条目里带 `semantic`（余弦相似度）与 `matched_keyword`（是否关键词命中），
便于排查"为什么这条被召回"。

## 记忆管理与冲突

分类之外，服务端还做三件事，都在 `memsvc/manager.py`，不碰数据库：

1. **来源约束**：`source=agent_generated` 的记忆不允许写 `viewpoint` / `profile`。模型自己的判断不进用户记忆。
2. **维度并存**：「长期看好 NVDA」属于 `horizon`，「当前估值太高」属于 `valuation`，两条并存，互不覆盖。
3. **真有冲突才覆盖**：只有*同一实体 + 同一维度 + 方向相反*（bullish vs bearish）的观点才 `supersede`；
   同一维度同方向视为补充，追加。`fact` 按同一 `period` 覆盖。`episode` 重要性低于 0.3 直接丢。

实体归一键固定为 `ticker → entity → theme → symbol`，大小写归一。

## kind / source / dimension

| 字段 | 取值 | 说明 |
|---|---|---|
| `kind` | `profile` / `viewpoint` / `fact` / `episode` | 记忆类型，决定衰减策略 |
| `source` | `user_explicit` / `user_inferred` / `agent_generated` / `external_source` | 来源，决定该不该写 |
| `dimension` | `fundamental` / `valuation` / `buy_intent` / `horizon` / `risk` | 观点维度，决定是否算冲突 |

## 迁移

```bash
# 新库：直接建表
psql "$DATABASE_URL" -f sql/schema.sql
# 老库：补列、回填、建索引（幂等，可重复执行）
psql "$DATABASE_URL" -f sql/002_memory_management.sql
```

迁移把历史行的 `valid_from` 回填为 `created_at`（不是 `now()`），否则旧记忆会全部显示成"刚刚生效"。
关键词索引依赖 `pg_trgm`，扩展装不上时脚本只 `RAISE NOTICE` 跳过，不影响其它变更。

## 当前限制

1. **单连接**。为了不引入 `psycopg-pool`，服务只维持一条异步连接，用 `asyncio.Lock` 串行化。本地开发够用，多实例部署前必须换连接池。
2. **没有 LLM 抽取**。抽取在 agent-service 侧做（`agents/memory_extractor.py`），本服务只负责判定与存储。这样记忆库保持"纯事实存储"，换模型不影响存量数据。
3. **关键词不是分词器**。中文按双字切片 + 停用表，够捞股票代码与专有名词；真正的分词（zhparser）留到检索效果不够时再上。
4. **去重靠阈值**。`0.95` 是经验值，对短句偏严、对长句偏松，需要拿真实数据校准。

## 运维

```bash
tail -f logs/app.err.log     # 运行日志
python scripts/smoke_test.py # 冒烟测试（会写入 test 数据）
# 没有数据库时验证 agent 侧链路：起本地桩，把 MEMORY_SERVICE_URL 指过去
python scripts/local_stub.py 8765
```

