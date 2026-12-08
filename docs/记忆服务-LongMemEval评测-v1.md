# 记忆服务 LongMemEval-S 实测报告（v1）

2026-12-09。对象是 `docs/记忆服务-优化-v1.md` 第十节三项优化（提交 `c85cb51`），用文档自己指定的 LongMemEval-S 标准在真实 PostgreSQL + pgvector 上实跑。

## 一句话结论

三项优化在检索层**没有带来任何可测提升**：修复后的实现与改动前的纯向量检索在 410 道同题上**逐题完全一致，零差异**；而最初提交的等权 RRF 融合是**负收益**（recall@1 从 0.4807 掉到 0.1624）。文档里被当作短板的 knowledge-update、multi-session 的 "0.0" 是 `recall_all@1` 口径（多 gold 题必须全部排第一）造成的假象，按 `any@1` 这两类实际是 0.9355 和 0.9279，本来就不差。

## 环境与方法

- 库：阿里云 PostgreSQL 16.16 + pgvector 0.8.7，经 SSH 隧道 `127.0.0.1:55433`；`memories` 表 51,622 行，`002_memory_management.sql` 已执行（18 列、7 索引）。
- 数据：`longmemeval_s.json` 500 题（470 有效 + 30 弃权）；库内 `lme-d12f8a0d-*` 410 题、`lme-chunk60-*` 60 题、`manual-*` 1 个。
- 做法：`--reuse` 复用库内既有向量，**只跑查询不重写**，每题一次 query embedding；`top_k=10`、chunk 6000、session 级去重后取 top-k。
- 指标：`recall_all@k`、`recall_mean@k`、`any@k`。

**数据覆盖的坑**：官方基线明细 `lme_eval_chunk60_k10.jsonl` 有 470 题，但当前库里 chunk60 那批只有 60 题有数据，另外 410 题在 `d12f8a0d`。所以对比统一取 **410 题交集**。

## 五组检索跑分（410 题有效数据，470 题计分）

| 方案 | recall@1 | recall@5 | recall@10 | any@1 |
|---|---|---|---|---|
| 纯向量（= 改动前行为） | 0.4807 | 0.8203 | 0.8509 | 0.7702 |
| 原提交：等权 RRF 融合 | **0.1624** | **0.4215** | 0.6982 | 0.2957 |
| 关键词权重 0.35 | 0.4082 | 0.8132 | 0.8559 | 0.6872 |
| 关键词权重 0.15 | 0.4435 | 0.8210 | 0.8521 | 0.7340 |
| 关键词仅补位（最终） | 0.4818 | 0.8203 | 0.8509 | 0.7723 |

`recall@k` 为 recall_mean 口径。

## 同题逐条对比（410 题，最终方案 vs 官方基线明细）

| 指标 | 基线 | 新版 |
|---|---|---|
| recall_all@1 | 0.2805 | 0.2805 |
| recall_mean@1 | 0.5523 | 0.5523 |
| recall_all@5 | 0.8780 | 0.8780 |
| recall_mean@5 | 0.9404 | 0.9404 |
| recall_all@10 | 0.9537 | 0.9537 |
| recall_mean@10 | 0.9754 | 0.9754 |

逐题 recall@1：**变好 0、变差 0、持平 410**。

这条同时是等价性证据：新实现没有损坏原有检索能力。

## 分类拆解（410 题，最终方案）

| 类型 | n | any@1 | any@5 | all@1 | mean@1 |
|---|---|---|---|---|---|
| single-session-assistant | 46 | 1.0000 | 1.0000 | 1.0000 | 1.0000 |
| single-session-user | 54 | 0.7778 | 0.9815 | 0.7778 | 0.7778 |
| single-session-preference | 20 | 0.7500 | 0.9000 | 0.7500 | 0.7500 |
| knowledge-update | 62 | 0.9355 | 1.0000 | 0.0000 | 0.4677 |
| multi-session | 111 | 0.9279 | 0.9910 | 0.0000 | 0.3937 |
| temporal-reasoning | 117 | 0.8462 | 0.9573 | 0.1026 | 0.4338 |

knowledge-update 与 multi-session 的 `all@1 = 0` 不等于检索失败：这两类题有多个 gold session，要求全部排第一，概率上近乎不可达。它们的 `any@1` 分别是 0.9355 和 0.9279，`any@5` 接近满分。**文档把它们列为优先修补的短板，前提判断有误**。

真正偏弱的是 temporal-reasoning：`any@1 = 0.8462`、`all@1 = 0.1026`，比前两类低一档，且它是单 gold 题，`all@1` 不受多 gold 影响。

## 根因：关键词路为什么是有害的

原实现在 `_KEYWORD_SQL` 里用 `content ILIKE ANY(...)` 命中后 **`ORDER BY created_at DESC`**——这是按时间排，不是按相关性排。与向量路做等权 RRF 融合，等于把「最近写入的」当成「最相关的」：

- 单例验证（题目 `58bf7951`）：gold 在纯向量里排第 1（cosine 0.5447），融合后掉到第 8，前三名全是 `sem=0.32~0.39` 的关键词命中行。
- 全量验证：recall@1 0.4807 → 0.1624。

只把权重降到 0.35 / 0.15 只能缓解（0.4082 / 0.4435），`single-session-assistant` 从 0.8214 掉到 0.5357，说明关键词信号与语义排序本质冲突。

## 本轮改动

1. `scripts/eval_longmemeval.py`
   - 修回第 287 行丢失的 `evaluate(...)` 调用（脚本原本跑不起来）。
   - 新增 `--reuse`（只检索、复用库内向量，必须显式给 `--run-tag`）、`--min-score`、`--no-hybrid`。
2. `memsvc/store.py`
   - `_merge` 从「两路等权 RRF」改为 **向量序为主 + 关键词仅在候选不足 top_k 时补位**，`matched_keyword` 保留。
   - `_KEYWORD_SQL` 增加命中词数 `kw_hits` 并按它排序，不再用 `created_at` 冒充相关性。
   - `search()` / `SearchIn` 增加 `hybrid` 开关，便于 A/B。
3. `memsvc/ranking.py`
   - `rrf_fuse()` 支持 `weights`；`W_KEYWORD_RRF = 0.15` 留档（当前主路径不再使用等权融合）。
4. `tests/test_memory_service_v2.py`
   - 旧的「两路都命中则分数最高」断言随语义变更替换为补位语义，并新增两条补位用例。单测 **619 passed**。

## 必须承认的问题

**关键词路目前是死代码。** 服务端 `over_fetch=3`、`top_k=10` 时向量候选取 150 条，而每题只有约 110 行，永远够用，补位条件不成立。所以「混合检索」这一项现在既无收益也无损耗，等于没接。

要它真正生效只有两条路：把向量召回压到 `top_k` 附近（先向量取 10 条，不足再补关键词），或者重做关键词路（用命中词覆盖率 × IDF，而不是 ILIKE 布尔）。前者能验证「软门槛导致召回不足时补位」的原始动机，后者才有机会提升精度。

**第十节的另外两项没测到。** Extractor 抽取分类、冲突判定都在写入链路，LongMemEval-S 是纯检索基准，构造不出「同一实体反向前后」的场景。它们只有单测覆盖（42 个用例）和两条本地桩冒烟，真实效果仍无数据。

## 复现方式

```powershell
# 隧道 + 服务
ssh -N -L 55433:127.0.0.1:5432 root@8.163.5.209
cd services\memory-service; ..\..\.venv\Scripts\python.exe run.py

# 只检索，复用库内 410 题向量
.venv\Scripts\python.exe services\memory-service\scripts\eval_longmemeval.py `
  --reuse --run-tag d12f8a0d --top-k 10 `
  --out .eval_data/lme_v2_d12_backfill_k10.jsonl

# 纯向量对照
... --no-hybrid --out .eval_data/lme_v2_d12_vec_k10.jsonl
```

明细与汇总落在 `.eval_data/lme_v2_d12_*.jsonl|.summary.json`。