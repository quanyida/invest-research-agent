# 单纯用 pgvector 做记忆服务：业界最佳实践 + 我们的实测坐标

> 调研时间 2026-12-09。约束前提：PostgreSQL 16.16 + vector 0.8.7 + pg_trgm 1.6，阿里云托管，**不引入新扩展**，1024 维中文为主。

## 一句话结论

在"不装任何额外扩展"的前提下，pgvector 做记忆服务的正确姿势是：**用 B-tree 过滤器把候选集砍到几百行以内，再让精确排序兜底；HNSW 只在单用户记忆量过千之后才真正接管**。真正决定效果的不是 HNSW 参数，而是过滤器与索引的配合方式，以及关键词到底该不该算独立一路。

## 一、先说我们库里的实测（这是最反直觉的一条）

我直接在远程生产库上跑了真实查询形状（`user_id` 过滤 + `valid_until IS NULL` + `ORDER BY embedding <=> q LIMIT 5`），结果：

| 项目 | 实测值 |
|---|---|
| 表总大小 | 1084 MB |
| 堆表（heap） | 83 MB |
| TOAST（向量溢出存储） | 367 MB |
| HNSW 索引 `idx_memories_embedding` | **403 MB**（≈ 7.8 KB/行） |
| 全部索引合计 | 629 MB |
| 活跃行数 / 用户数 | 51,622 / 475（单用户最多 119 行） |

**实际执行计划：`Index Scan using idx_memories_entity`（B-tree）+ `top-N heapsort`，1.3–1.5 ms，1056 buffers。**

也就是说：HNSW 索引那 403 MB，在当前查询形状下**完全没被用到**。即使 `SET enable_seqscan = off` 强制，规划器仍然选 B-tree 扫描 + 内存排序，返回的 id 与默认计划逐字节一致——这是**精确检索**，不是近似检索。

这解释了为什么我试的四组参数（ef_search 40/100 × iterative_scan off/relaxed）返回结果完全相同：这两个开关根本不参与这个计划。

顺带确认了几个 GUC 行为：`hnsw.ef_search` 默认确实是 40，`hnsw.iterative_scan` 默认 off，两者都能 `SET LOCAL` 成功（阿里云没拦）；但在一条新连接里直接 `SHOW hnsw.ef_search` 会报 `UndefinedObject`，必须先触碰一次 `vector` 类型让扩展库加载。健康检查脚本里踩这个坑会误判成"参数不可用"。

原因不复杂：单用户只有 119 行，规划器算出来"按 user_id 走 B-tree 捞 119 行 + 排序"比"HNSW 扫 40 个候选、再被 `user_id` 和 `valid_until` 过滤掉 99.8%"便宜得多。这正是官方文档警告的 overfiltering 场景，只不过我们的数据量小到"精确扫描比近似扫描还快"。

代价是这份成本随单用户行数**线性增长**（119 行 ≈ 9 buffers/行）。粗算：单用户记忆到 1000 行左右约 10 ms，到 5000 行约 50 ms，到 1 万行就进入百毫秒级。**这就是该切回 HNSW 的信号点**，不是总的表行数。（这是按实测 buffers/行 外推的估算，未实跑验证。）

## 二、业界公认的 golden path

各家（AWS、Timescale、Crunchy Data、SME Cookbook）给出的默认配置高度一致：

| 决策点 | 共识默认值 | 说明 |
|---|---|---|
| 向量类型 | `halfvec(N)` 优先于 `vector(N)` | FP16，存储与索引内存减半，配合 rerank 时召回几乎无损 |
| 距离 | 归一化文本用 cosine（`<=>` + `vector_cosine_ops`） | 算子必须与 opclass 匹配，否则索引不被使用 |
| 索引 | HNSW，`m=16`、`ef_construction=64~128` | AWS 建议 128 起步，pgvector 默认 64 |
| 查询 | `SET LOCAL hnsw.ef_search = 100` | 默认 40 被 AWS 明确点名"生产上太低" |
| 过滤查询 | `SET LOCAL hnsw.iterative_scan = relaxed_order` | 0.8.0 引入，专治 overfiltering |
| 批量导入 | 先 COPY 灌数据，再建 HNSW | 往活索引里逐条插比一次性建慢，图质量也更差 |
| 维度上限 | HNSW 硬上限 2000 维（float32） | 我们 1024 维，安全 |

ef_search 的速度代价大致是线性的：40→1x、100→约 2x、200→约 4x、400→约 8x 延迟。注意 `dbi services` 提醒过一点：热缓存下做 ef_search 对比会得出"100 比 40 更快"的假象，因为差异被缓存状态掩盖了，必须冷启动重测。

## 三、按性价比排序的六个落点

### 1. 过滤器列上的 B-tree 才是主力索引（我们已经做对了）

官方文档把过滤检索拆成三条路，按选择性从低到高：

- 过滤列建普通 B-tree / 多列 B-tree —— 选择性高时最好
- 部分索引 `WHERE <predicate>` —— 过滤值只有少数几个时
- 按过滤列 LIST 分区 —— 过滤值很多时

我们的 `idx_memories_active (user_id, kind, created_at DESC) WHERE valid_until IS NULL`、`idx_memories_entity`、`idx_memories_tenant_time` 全部是这条路，而且带 `valid_until IS NULL` 部分谓词——**这正是标准答案**。

一个必须记住的硬约束：**部分索引只在查询谓词里包含完全相同条件时才生效**，否则即使 `enable_seqscan=off` 也会静默退化为顺序扫描。我们此前已经踩过一次（`%估值%` 那条）。

### 2. 该切 HNSW 的时候，参数这样配

判断信号不是表总行数，而是**单用户候选行数**（或过滤后仍剩几万行的场景）：

```sql
BEGIN;
SET LOCAL hnsw.ef_search = 100;          -- 默认 40 太低；官方建议 ≥ 2×LIMIT
SET LOCAL hnsw.iterative_scan = relaxed_order;  -- 0.8.0+，专治过滤后返回不足
-- 若仍不够：
-- SET LOCAL hnsw.max_scan_tuples = 50000;      -- 默认 20000
-- SET LOCAL hnsw.scan_mem_multiplier = 2;      -- 默认 1
SELECT id, content FROM memories
WHERE user_id = $1 AND valid_until IS NULL AND embedding IS NOT NULL
ORDER BY embedding <=> $2::vector LIMIT 5;
COMMIT;
```

三个模式的取舍：`off`（0.8 之前行为，快但可能返回不足）、`strict_order`（严格距离序，选择性过滤时慢）、`relaxed_order`（返回数量对、序近似，**AWS 推荐生产用这个**）。`relaxed_order` 想拿回严格序，可以包一层 `MATERIALIZED` CTE 在外层再排序——这也是官方给的做法。

一个关键推论：**iterative_scan 就是官方版的"关键词补位"**。我们现在用关键词路去补 HNSW 漏掉的候选，本质是在应用层手工实现 0.8.0 已经内建的能力。等单用户记忆量涨上来，第一件事应该是开 iterative_scan，而不是继续调 RRF 权重。

### 3. 关键词这条路：pg_trgm 不能当中文通道

这条是我们最该接受的坏消息，且有多方独立印证：

- 我们自己实测：`pg_trgm` 对 2 字词元恒为 0（三个 trigram 全带空格填充），`%2字%` 走不了 GIN trigram 索引（需 ≥3 字符）
- `pg-hybrid-rag` 文档明说：CJK 必须 `pg_bigm` 才有有效关键词检索，否则关键词引擎**退化为 pg_trgm（degraded）**
- 阿里云分词选型把 `ngram(2,2)` 归到"索引体积和写入量通常更大"那一档
- 火山引擎 `pg_textsearch` 文档明说：无空格语言可能在内部切块边界处切断词语；跨分区 IDF 各算各的，分数不在同一尺度

我复跑了 `EXPLAIN` 确认现状：`%英伟达%`、`%半导体%` 走 `idx_memories_content_trgm`；`%估值%`（2 字）走不了。

结论：在不装 `pg_jieba` / `pg_bigm` 的前提下，**中文没有真正的关键词检索能力**。我们现在的"关键词路"准确说是"自己做分词 + 打分，只借 PG 的 `ILIKE` 做字符串比对"——它是**过滤器**，不是检索器。这个定位必须明确，否则会一直误以为有两条召回通道。

### 4. 混合检索的正确形态：只在候选内加权，不新增召回源

这是本轮最值得改的设计判断。业界 RRF 的做法确实是两路召回 + `FULL OUTER JOIN`：

```sql
WITH vec AS (SELECT id, row_number() OVER (ORDER BY embedding <=> $1) rnk
             FROM memories WHERE user_id=$2 ORDER BY embedding <=> $1 LIMIT 40),
     kw  AS (SELECT id, row_number() OVER (ORDER BY kw_score DESC) rnk
             FROM ... LIMIT 40)
SELECT coalesce(v.id,k.id), coalesce(1.0/(60+v.rnk),0)+coalesce(1.0/(60+k.rnk),0) AS rrf
FROM vec v FULL OUTER JOIN kw k USING (id) ORDER BY rrf DESC LIMIT 8;
```

RRF 的唯一硬优势是**与量纲无关**，所以 cosine 距离和 `ts_rank_cd` 不用归一就能合。

但 mem0 v3 走的是另一条路，而且我认为对我们更合适：**关键词与实体都只能加权，不能进入候选集**。它的 `combined = min((semantic + bm25 + entity) / max_possible, 1.0)`，关键词路即使命中，也只是在向量已召回的候选里加权。

我们上一轮已经把它改成"向量序为主 + 关键词仅不足 top_k 时补位"，方向对了一半。下一步应该是：**把补位也去掉，改成纯加权**。理由是补位会把"字面命中但语义不相关"的记忆塞进上下文——一个用户问"英伟达估值"，字面命中"英伟达"但讲的是供应链的记忆，语义相关度可能排第 40，靠补位进到第 3，就是在污染上下文。

顺带一个量化的底气：PGConf EU 2026 的实测里，`ts_rank_cd` 全表排序 p50 695 ms / p95 1778 ms，而 HNSW 向量路 1.4 ms。真按等权两路做，关键词那路会主导延迟，收益却不一定。

### 5. Schema 上还缺的两个字段

对照 Oracle 的多租户记忆 schema 模板，八张记忆表统一六类列：identity / payload / vector / **provenance**（`written_by`、`source_event_id`）/ **versioning**（`version`、`superseded_by`）/ **temporal**（`valid_from`、`valid_until`、`created_at`、`deleted_at`）。

我们已经有 temporal 全套（`valid_from` / `valid_until`）和部分 provenance，缺的是：

- **`embed_model` 列**。AWS 的 DynamoDB 方案、SME Cookbook、MS Learn 三处都强调：换 embedding 模型时，必须能按模型版本筛出待重嵌的行。我们现在只在 `metadata` 里可能有，等于没有可查询的确定性字段。
- **`CHECK (vector_dims(embedding) = 1024)`**。DDL 里写 `vector(1024)` 已经强约束了维度，但显式 CHECK 能在迁移/回填时把脏数据挡在更早的地方。SME Cookbook 明确列为必做项。

另外，`dimension` 那一列与 `metadata.dimension` 的双写问题，正规解法就是"sot 单列 + 其余派生"，别再往下拖。

### 6. 运维三件事（现在没做，出问题会很晚才发现）

1. **`idx_scan = 0` 就是告警**。SME Cookbook 原话：索引扫描计数为 0，说明 opclass 写错了或规划器在走顺序扫描。我们已经知道 `idx_memories_embedding` 在当前查询形状下大概率是 0 扫描——403 MB 白占空间，但也要知道它会在什么时候开始被用。
2. **死元组与定期重建**。HNSW 的死元组问题很实在：一条 6 KB 的向量行，50 万次 UPDATE 就是 3 GB 死空间；更糟的是 `ef_search` 调小后，如果 top-k 恰好都是死元组，查询会返回 **0 条**（pgvector issue #244）。我们评测时批量写 4.5 万行，就是典型的高 churn。对策：`autovacuum_vacuum_scale_factor` 从 0.2 调到 0.01–0.05，死行 >10% 告警，HNSW 召回随时间漂移就定期 `REINDEX CONCURRENTLY`（掉召回前先重建，不是等坏了再建）。
3. **golden set 回归**。我们已经比业界建议的更强——手上有 LongMemEval 410 题。cookbook 建议 50–200 条标注问题，季度在 production-sized staging 上复测 `recall@k` 和 p95。这条我们照做成本极低。

## 四、和 mem0 / Letta / 各云厂商模板的定位差异

| 方案 | 存储 | 召回通道 | 冲突处理 |
|---|---|---|---|
| mem0 v3（默认） | Qdrant 为主，可插 pgvector | 向量 + 关键词 + 实体加成，三者**只在向量候选内**融合 | 塞进抽取 prompt，只做 ADD；去重靠 md5 |
| Letta 自托管 | pgvector，纯向量 | 只有向量；`conversation_search` 同一套机制 | agent 自主换页，不做矩阵判定 |
| 腾讯云 PG Agent 记忆 | 单表 append-only + RLS | 向量 + 图（AGE）+ 关系表三合一 | `expires_at` + `importance * EXP(-0.01*天)` 衰减 |
| Oracle 多租户模板 | 八张分类型表 | 每类型按需带/不带向量列 | insert / supersede / expire / hard-delete 四操作 + RLS |
| MemoriesDB（论文） | PG16 + pgvector，append-only | 多视图子向量（语义/词法/trigram/摘要）+ 边表 | `id_time` 做时间轴主键 |

我们的位置很清楚：**用一张宽表 + `valid_until` 软失效 + 确定性冲突矩阵**，比 mem0 更可控，比 Letta 多了时间轴，比云厂商模板轻。这个取舍本身是合理的，不需要为了"对标"去拆成八张表——那是多租户 SaaS 的要求，不是作品集的要求。

## 五、结论：该做什么，不该做什么

**现在就该做（成本低、收益确定）**

- 给 `memories` 加 `embed_model` 列 + `CHECK (vector_dims(embedding) = 1024)`，收口 `dimension` 双写
- 关键词路从"补位"改成"候选内加权"，不再新增召回源
- `autovacuum_vacuum_scale_factor` 调到 0.01–0.05，加死行比例监控
- 加一条 `idx_scan` 巡检：确认 HNSW 索引到底有没有被用过

**等单用户记忆量过千再做**

- 开 `hnsw.ef_search=100` + `hnsw.iterative_scan=relaxed_order`，跑一次 `--no-hybrid` 对照，看关键词路是否还有存在必要
- 若候选集仍大，再考虑 `halfvec`（1024 维 float32 → FP16，存储对半砍）；不先做是因为 403 MB 索引在 5 万行时换 halfvec 省 200 MB，收益不抵改造风险

**现在明确不该做**

- 不要上分区。5 万行、475 用户，分区只会让部分索引失效、DDL 变复杂
- 不要为了 BM25 去换库或装扩展。PG 16 上可用的五个 BM25 扩展（pg_search / VectorChord-BM25 / pgx-bm25 / pg_fts / pg_bestmatch）要么不兼容 16，要么过不了阿里云白名单
- 不要继续在 ef_search 上做文章。当前查询形状下它不生效，任何对比实验都会得出"没差别"的假结论

## 六、未验证

- 单用户记忆量增长到多少行时，规划器才会从 B-tree 精确扫描切到 HNSW。上面"约 1000 行"是按 9 buffers/行外推的，**没有实跑**。验证方法：造 1 个用户 + 5000 条记忆，看 `EXPLAIN` 是否换成 `idx_memories_embedding`。
- `relaxed_order` 在我们 1024 维、单用户几百行规模下是否还能触发（候选集太小的话可能直接走精确扫描，开关无效）。
- 阿里云是否允许在连接池里稳定 `SET LOCAL hnsw.*`（本次单连接验证通过，连接池 + pgbouncer 事务模式下的行为未测）。
- pgvector 0.8.7 是否包含 istanbul 那份分享提到的 `CVE-2026-3172` 修复（该 CVE 在 0.8.2 修复，我们版本更高，推断安全但未查证 changelog）。

## 参考来源

- [Running pgvector in production on Amazon Aurora PostgreSQL — AWS](https://aws.amazon.com.rproxy.govskope.ca/blogs/database/running-pgvector-in-production-on-amazon-aurora-postgresql/)
- [pgvector 0.8.0 官方文档（索引、过滤、iterative scan）](https://access.crunchydata.com/documentation/pgvector/0.8.0/pdf/pgvector.pdf)
- [pgvector-semantic-search golden path — Timescale](https://lobehub.com/vi-VN/skills/timescale-pg-aiguide-pgvector-semantic-search)
- [pgvector Best Practices — PostgreSQL SME Cookbook](https://postgresql.codeguides.io/pgvector-embeddings/best-practices/)
- [How to scale vector search in Postgres — ClickHouse](https://clickhouse.com/fr/resources/engineering/scale-vector-search-postgres)
- [Embedding Workloads as a New Stress Test for Postgres — postgresql.istanbul](https://postgresql.istanbul/uploads/slides/31a5b682279dfc8f2a3d715ac0c360af.pdf)
- [Manage Index Lifecycle and Embedding Updates — Microsoft Learn](https://learn.microsoft.com/fil-ph/training/modules/implement-vector-search-azure-database-postgresql/4-manage-index-lifecycle-embedding-updates)
- [From Prompt to Persistence: Multi-Tenant Agent Memory Schemas — Oracle](https://blogs.oracle.com/developers/from-prompt-to-persistence-part-1-designing-multi-tenant-agent-memory-schemas-for-saas)
- [Agent 长期记忆功能概述 — 腾讯云](https://intl.cloud.tencent.com/zh/document/product/409/80363)
- [MemoriesDB: A Temporal-Semantic-Relational Database for Long-Term Agent Memory](https://arxiv.org/html/2511.06179)
- [Hybrid Search in PostgreSQL — PGConf EU 2026](https://www.postgresql.eu/events/pgconfeu2026/sessions/session/8522/slides/1005/pgconfeu_hybrid_search.pdf)
- [Hybrid Search in PostgreSQL: The Missing Manual — ParadeDB](https://www.paradedb.com/blog/hybrid-search-in-postgresql-the-missing-manual)
- [pgvector, a guide for DBA — Part 2: Indexes — dbi services](https://www.dbi-services.com/blog/pgvector-a-guide-for-dba-part-2-indexes-update-march-2026/)
- [中文分词器选型 — 阿里云 PolarDB](https://help.aliyun.com/zh/polardb/polardb-for-postgresql/chinese-tokenizer-selection)
- [全文检索 pg_textsearch + pg_jieba 中文索引 — 火山引擎](https://docs.volcengine.com/docs/aidap/pg_textsearch?lang=zh)
- [pg-hybrid-rag（CJK 需 pg_bigm，否则退化为 pg_trgm）](https://gkachru.github.io/pg-hybrid-rag/)
- [Store AI Agent Memory in TiDB（is_active + TTL + 子查询保 top-k）](https://docs.pingcap.com/ai/agent-memory/)