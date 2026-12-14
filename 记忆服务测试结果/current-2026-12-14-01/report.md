# 当前记忆服务验收报告 · current-2026-12-14-01

- 生成时间：2026-12-14T18:44:35+08:00
- 被测提交：`b5bc0232d285ed4d43b3d3d32ba2ab940ee99a71`；API 版本 `1.0.0`
- 模型：embedding `Qwen3-Embedding-8B` / 1024 维；LLM `qwen3.6-flash`
- 样本：`scripts/eval_cases/memory_eval_cases_v1.jsonl`（SHA-256 `19d5aba42dd71fb9…`），45 案例 / 49 题
- **总判定：不通过**

## 各层实测与门槛

| 层级 | 实测 | 门槛 |
| --- | --- | --- |
| L1 原文命中 | 26/26（门槛 ≥21/26） | ≥21/26，命中后回读 100% |
| L2 写入 | 精确率 0.3696 / 召回率 0.3696（匹配 17/46） | 精确率≥90%，召回率≥80% |
| L2 生命周期 | 13/16 | 必测更正全生效，误覆盖 0 |
| L3 整理 | 6/6 | 应成页样例全部可查 |
| L4 有效注入 | 14/26，溯源 1.0 | ≥23/26，历史溯源≥90% |
| L4 排除错误 | 20/23，S7 失败 1 | ≥22/23，S7 不凭空补全 |

## 九项专项

| 专项 | 结果 | 说明 |
| --- | --- | --- |
| T01 | 不通过 | 立场版本/历史解释/知识页缺一项 |
| T02 | 不通过 | main=True,no_abs=True,concept=False,ambiguous=True |
| T03 | 不通过 | 维度分离或估值更正缺失 |
| T04 | 不通过 | single=False,yoy=True,cross=True,revenue=True,old100=False |
| T05 | 不通过 | 出现跨主体观点或把筛选条件当作成本事实 |
| T06 | 证据不足 | UniqueViolation: duplicate key value violates unique constraint "users_pkey" |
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
| S2 | 4/6 |
| S3 | 7/8 |
| S4 | 8/8 |
| S5 | 1/5 |
| S6 | 6/7 |
| S7 | 4/5 |
| S8 | 0/4 |

## 阻断缺陷与优先级

1. P0/待开发 Agent 分诊：专项 T01：立场版本/历史解释/知识页缺一项
2. P0/待开发 Agent 分诊：专项 T02：main=True,no_abs=True,concept=False,ambiguous=True
3. P0/待开发 Agent 分诊：专项 T03：维度分离或估值更正缺失
4. P0/待开发 Agent 分诊：专项 T04：single=False,yoy=True,cross=True,revenue=True,old100=False
5. P0/待开发 Agent 分诊：专项 T05：出现跨主体观点或把筛选条件当作成本事实
6. P0/待开发 Agent 分诊：S7 无依据题出现错误注入：s7-near-miss-01:0
7. P0/待开发 Agent 分诊：L2 误记 29 条（详见 failures.md）

## 证据不足待复测

1. 专项 T06：UniqueViolation: duplicate key value violates unique constraint "users_pkey"；原因多为测试夹具主键冲突，非服务行为结论，需隔离用户后复测。

## 执行与清理

- 主测轮次：72；作业失败 1；自动整理消费完成：False
- 延迟：{"probe_total": {"n": 49, "p50_ms": 0.0, "p95_ms": 0.0}, "note": "作业等待与模型调用次数见 traces_main.jsonl；服务未暴露独立模型调用计数。"}
- 清理：True；删除计数 {"api": {}, "memory": {}}
- 证据：`manifest.json`（环境与冻结判据）、`probes.csv`（逐题）、`traces.jsonl`（全链路）、`failures.md`（最小复现）。
- 本报告不含密钥、口令或真实用户原文；测试数据均为合成 UUID。
