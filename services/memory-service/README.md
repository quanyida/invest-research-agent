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
  "content": "用户判断 NVDA 在 2026Q4 因 CPO 放量超预期，看多到 210",
  "kind": "viewpoint",
  "agent_id": "research-agent",
  "metadata": {"ticker": "NVDA"},
  "importance": 0.8,
  "dedupe_threshold": 0.95
}
```

`dedupe_threshold` 传 `null` 可以关掉去重，强制插入。

### 查

```json
POST /search
{
  "user_id": "4e2dae59-...",
  "query": "英伟达后面还能涨吗",
  "top_k": 5,
  "kinds": ["viewpoint", "fact"],
  "min_score": 0.5
}
```

返回按 cosine 相似度降序，`score` 是 `1 - 距离`，范围 0~1。

## kind 约定

| kind | 用途 | 特点 |
|---|---|---|
| `profile` | 用户画像、持仓、偏好 | 长期有效 |
| `viewpoint` | 对具体标的的判断 | 会变，用 supersede 覆盖 |
| `fact` | 财报、事件、宏观数据 | 有有效期 |
| `episode` | 某次研究的中间结论 | 会衰减 |

`kind` 不做枚举校验，服务端只当字符串用，方便你后加类型。

## 当前限制

1. **单连接**。为了不引入 `psycopg-pool`，服务只维持一条异步连接，用 `asyncio.Lock` 串行化。本地开发够用，多实例部署前必须换连接池。
2. **没有 LLM 抽取**。写入的是原文，不做事实抽取和归并。mem0 那套 one-pass 抽取在中文上效果不好，这层要自己控。
3. **只有向量一路**。中文关键词召回还没接 pg_bigm，纯语义在专有名词（股票代码、型号）上会漏。这是下一步最值得补的。
4. **去重靠阈值**。`0.95` 是经验值，对短句偏严、对长句偏松，需要拿真实数据校准。

## 运维

```bash
tail -f logs/app.err.log     # 运行日志
python scripts/smoke_test.py # 冒烟测试（会写入 test 数据）
```
