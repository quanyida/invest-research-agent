# Memory Eval 全量用例 JSONL 迁移验收

开发位于 Windows 本地独立 worktree，分支 feature/memory-summary-jsonl，保护了原目录修改。
发起时 origin/main 为 5a032084056ec42f1f886fadf6692fc2eeb1b3ac，
在其上复用已经独立验收的 PR #19 提交 6ce78bafc9daaf230e9ba3454b1e4464f395ba53，
没有再做一套 Main/Seeded/Trace 迁移。

## 标准 Case 与存储边界

每行一个 core.TestCase：id、version、domain、mode、metadata、rubric_ref、steps；
每个步骤的 input 负责输入，expectations.answer / expectations.process 负责期望。
这是项目已有结构，不在用例中配置执行器或规则权重。

- 问题独立于过程检查：26 个 answer_only Case 保存原问句、类别和答案正负匹配条件。
  过程 Case 引用稳定 question_case_id、segment 或 boundary；各自使用独立 Rubric。
- dialogue.jsonl 不是 Case：每轮保存两条带角色的原文消息、原消息 ID、
  原时间、request_id 和 run_id。mock_responses.json 仍保留按摘要边界组织的响应对象。
- 冻结 collection.json、评分报告、Rubric、Calibration 与配置保留 JSON。
  历史采集可以用新版 Case 直接回放，不在日常路径保留旧 Gold/问句解析。
- 无生产服务、数据库、摘要算法、历史召回算法、Answer Eval 或生命周期改动。

## 数量

| 子集 | Case | Step | 探针 | Gold/计分项 |
|---|---:|---:|---:|---:|
| Long-term Main | 45 | 121 | 49 | 原标准 104，校准 215 |
| Seeded | 1 | 4 | 2 | 9 |
| 自然对话 smoke | 1 | 4 | 0 | 5 |
| Memory Trace | 1 | 4 | 2 | 12 |
| Conversation Summary 问题定义 | 26 | 26 | 26 | 26 个 A/B 答案规则 |
| Segment quality | 38 | 38 | 0 | 38 |
| Overview quality | 8 | 8 | 0 | 8 |
| Overview rebuild | 36 | 36 | 0 | 36 |
| Retrieval | 26 | 26 | 引用同一批 26 题 | 26 |
| Raw recall | 18 | 18 | 引用其中 18 题 | 18 |
| Token efficiency | 36 | 36 | 引用同一批 26 题，另 10 个边界 | 36 |

摘要套件保留 100 轮、200 条消息、26 个实际问句、162 个过程检查点以及 26 个答案规则。
表中引用不增加独立探针。源语义哈希覆盖全部原对话、全部问句、A/B 答案规则及过程期望，
包括原先由代码实例化的版本、源 ID、排除条件和 Token 计数检查。S1–S8 分布仍是 5/5/8/8/5/5/5/4。

T01–T09 的完整端到端定义目前都缺少统一可执行输入或受控采集条件；仅归档，不计入 Case 数。
具体缺口见 special/scenarios.md（反转回源、别名歧义、观点维度、报告期、误召回、
租户/用户矩阵、真实静默期、故障恢复、四档预算）。现有 Seeded 和 Trace 不冒用编号。

## 前后对照

- 三份同源冻结 collection（历史 release-mock、release-live、live-scored）：每份 162 个过程检查；
  逐题期望、原始观测、评语、结果、A/B 与汇总完全相等，均为 162/162 对齐。
- Long-term Main 冻结评分 v1 27/45，v2 42/45，前后报告逐字节相同。
  本次未改 Seeded/Natural、Trace 的数据、规则或采集逻辑。沿用 PR #19 的冻结对照：
  Seeded 9/9 可评、93.75；Natural 3/5 可评、50.00；Trace 12/12 可评、83.33。
  已测为空可评分，缺观测显示 N/A。
- 本地 Mock 新跑：分段 37/38、总览 6/8、重建 33/36、召回 26/26，
  原文 12 通过/6 未触发，Token 36/36；不提供真实回答准确率。
- 本地 Live 新跑使用 qwen3.6-flash：10 个分段、10 个总览全部落库；分段 36/38、
  总览 4/8、重建 24/36、召回 25/26（F1 95.83%）、原文 12 通过/6 未触发、
  Token 36/36。真实回答 A/B 为 25/26（开摘要）对 4/26（关摘要）。
  Q10 未命中预期分段；开摘要仍答错 Q24。56 次 Token provider 探针，无探针错误。
  新一次模型输出与历史质量波动不等于格式迁移改变评分；同一采集的逐项结果才用于等价对比。
- 本地全量 861 通过、0 跳过（启用临时 PostgreSQL opt-in 集成）；单独 Answer Eval 99 通过。
  旧 Live collection 已通过新版 CLI 回放。

## 重跑

从仓库根运行，默认生成新的 output 目录，以下路径按环境调整：

    python -m agent_eval.memory --suite all --mode mock --out .eval_data/memory-jsonl-mock
    python -m agent_eval.memory --suite conversation-summary --mode live --env-file .env --out .eval_data/memory-jsonl-live
    python -m agent_eval.memory --suite conversation-summary --summary-replay <collection.json> --out .eval_data/memory-jsonl-replay

临时 PostgreSQL 的 bin 不在 PATH 时加 --pg-bin。模型调用只使用合成对话。报告中区分
真实模型能力问题和格式迁移；没有因为质量失败修改 Gold，也没有把历史归档当作本次在线运行。

## 目录树（改造前，远端 Main）

    └── agent_eval/
        ├── cases/
        │   └── memory/
        │       ├── conversation_summary/
        │       │   ├── dialogue.json
        │       │   ├── mock_responses.json
        │       │   ├── overview_quality/
        │       │   │   └── gold.json
        │       │   ├── overview_rebuild/
        │       │   │   └── gold.json
        │       │   ├── questions.json
        │       │   ├── raw_recall/
        │       │   │   └── gold.json
        │       │   ├── retrieval/
        │       │   │   └── gold.json
        │       │   ├── segment_quality/
        │       │   │   └── gold.json
        │       │   └── token_efficiency/
        │       │       ├── answer_gold.json
        │       │       └── gold.json
        │       └── long_term/
        │           ├── main/
        │           │   ├── memory.jsonl
        │           │   ├── memory_calibration.json
        │           │   ├── memory_eval_cases_v1.jsonl
        │           │   └── seeded.jsonl
        │           ├── manifest.json
        │           ├── special/
        │           │   └── scenarios.md
        │           └── trace/
        │               ├── memory_trace.jsonl
        │               └── trace.jsonl
        └── memory/
            ├── __init__.py
            ├── __main__.py
            ├── capture.py
            ├── collectors.py
            ├── domain.py
            ├── evaluation.py
            ├── paths.py
            ├── review.py
            ├── rubrics/
            │   ├── memory-process-v2.json
            │   ├── memory-process.json
            │   └── memory-trace.json
            ├── summary_collect.py
            ├── summary_pg.py
            ├── summary_score.py
            ├── tests/
            │   ├── __init__.py
            │   ├── test_memory_review.py
            │   └── test_summary_eval.py
            ├── trace.py
            └── v3.py

## 目录树（改造后）

    └── agent_eval/
        ├── cases/
        │   └── memory/
        │       ├── conversation_summary/
        │       │   ├── cases.jsonl
        │       │   ├── dialogue.jsonl
        │       │   ├── mock_responses.json
        │       │   ├── overview_quality/
        │       │   │   └── cases.jsonl
        │       │   ├── overview_rebuild/
        │       │   │   └── cases.jsonl
        │       │   ├── raw_recall/
        │       │   │   └── cases.jsonl
        │       │   ├── retrieval/
        │       │   │   └── cases.jsonl
        │       │   ├── segment_quality/
        │       │   │   └── cases.jsonl
        │       │   └── token_efficiency/
        │       │       └── cases.jsonl
        │       └── long_term/
        │           ├── main/
        │           │   ├── cases.jsonl
        │           │   └── memory_calibration.json
        │           ├── manifest.json
        │           ├── special/
        │           │   ├── memory.jsonl
        │           │   ├── scenarios.md
        │           │   └── seeded.jsonl
        │           └── trace/
        │               └── cases.jsonl
        └── memory/
            ├── __init__.py
            ├── __main__.py
            ├── capture.py
            ├── cases.py
            ├── collectors.py
            ├── domain.py
            ├── evaluation.py
            ├── historical.py
            ├── paths.py
            ├── review.py
            ├── rubrics/
            │   ├── memory-process-v2.json
            │   ├── memory-process.json
            │   ├── memory-smoke.json
            │   ├── memory-trace.json
            │   ├── summary-answer.json
            │   └── summary-process.json
            ├── summary_cases.py
            ├── summary_collect.py
            ├── summary_pg.py
            ├── summary_score.py
            ├── tests/
            │   ├── __init__.py
            │   ├── test_cases.py
            │   ├── test_memory_review.py
            │   └── test_summary_eval.py
            ├── trace.py
            └── v3.py
