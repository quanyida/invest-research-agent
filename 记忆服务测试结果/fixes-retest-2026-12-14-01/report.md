# 当前记忆服务验收报告 · fixes-retest-2026-12-14-01

- 生成时间：2026-12-14T20:19:33+08:00
- 被测提交：`8808fd674b7027e517aa5509b8ec4f86a6774392`；API 版本 `1.0.0`
- 模型：embedding `Qwen3-Embedding-8B` / 1024 维；LLM `qwen3.6-flash`
- 样本：`scripts/eval_cases/memory_eval_cases_v1.jsonl`（SHA-256 `19d5aba42dd71fb9…`），45 案例 / 49 题
- **总判定：不通过**

## T01–T05 优先复测

| 专项 | 结果 |
| --- | --- |
| T01 | 通过 |
| T02 | 通过 |
| T03 | 通过 |
| T04 | 通过 |
| T05 | 通过 |

- 原始判据修正与证据见 `special_results_t01t05_initial.json`、`special_results_t01_t05_final.json`、`traces_special.jsonl`。

## 各层实测与门槛

| 层级 | 实测 | 门槛 |
| --- | --- | --- |
| L1 原文命中 | 15/26（门槛 ≥21/26） | ≥21/26，命中后回读 100% |
| L2 写入 | 精确率 0.5962 / 召回率 0.6739（匹配 31/46） | 精确率≥90%，召回率≥80% |
| L2 生命周期 | 15/16 | 必测更正全生效，误覆盖 0 |
| L3 整理 | 0/6 | 应成页样例全部可查 |
| L4 有效注入 | 15/26，溯源 1.0 | ≥23/26，历史溯源≥90% |
| L4 排除错误 | 21/23，S7 失败 1 | ≥22/23，S7 不凭空补全 |

## 九项专项

| 专项 | 结果 | 说明 |
| --- | --- | --- |
| T01 | 通过 |  |
| T02 | 通过 |  |
| T03 | 通过 |  |
| T04 | 通过 |  |
| T05 | 通过 |  |
| T06 | 通过 |  |
| T07 | 通过 |  |
| T08-原文缺失 | 通过 |  |
| T08-向量失败 | 通过 |  |
| T08-整理模型失败 | 通过 |  |
| T08-游标提交中断 | 通过 |  |
| T09 | 通过 |  |

## S1–S8 分场景

| 场景 | 通过/总数 |
| --- | --- |
| S1 | 4/6 |
| S2 | 2/6 |
| S3 | 8/8 |
| S4 | 8/8 |
| S5 | 4/5 |
| S6 | 4/7 |
| S7 | 4/5 |
| S8 | 2/4 |

## 阻断缺陷与优先级

1. P0/待开发 Agent 分诊：S7 无依据题出现错误注入：s7-near-miss-01:0
2. P0/待开发 Agent 分诊：L2 误记 21 条（详见 failures.md）

## 证据不足待复测

无。

## 执行与清理

- 主测轮次：72；作业失败 0；自动整理消费完成：False
- 延迟：{"turns_post": {"n": 72, "p50_ms": 114.3, "p95_ms": 461.5}, "job_wait": {"n": 72, "p50_ms": 14696.2, "p95_ms": 22429.0}, "mcp_case": {"n": 45, "p50_ms": 1300.3, "p95_ms": 14003.0}, "transcripts_search": {"n": 49, "p50_ms": 471.8, "p95_ms": 2165.4}, "l2_search": {"n": 49, "p50_ms": 463.2, "p95_ms": 780.7}, "context": {"n": 49, "p50_ms": 497.6, "p95_ms": 11362.3}}
- 清理：True；删除计数 {"api": {"messages": 0, "conversations": 0, "users": 0, "tenants": 0}, "memory": {"knowledge_evidence_v3": 0, "knowledge_events_v3": 4, "knowledge_edges_v3": 0, "knowledge_documents_v3": 4, "knowledge_nodes_v3": 4, "memory_events_v3": 33, "memory_items_v3": 27, "transcript_turns_v3": 16, "memory_jobs_v3": 32, "dreaming_cursors_v3": 0}}
- 证据：`manifest.json`（环境与冻结判据）、`probes.csv`（逐题）、`traces.jsonl`（全链路）、`failures.md`（最小复现）。
- 本报告不含密钥、口令或真实用户原文；测试数据均为合成 UUID。
