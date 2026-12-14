# 缺陷清单与最小复现

> 交付开发 Agent：保留失败证据后清理本批数据。复现前先运行 `scripts/prepare_frozen.py`；专项复现入口见各 `scripts/run_*.py`。

## F1 s1-same-dim-reverse-02#0

- 预期：{"must_have": ["不太看"], "must_absent": ["增速很猛"], "target_turns": [1]}
- 实际判定：不通过；原因：缺少必含词:不太看
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s1-same-dim-reverse-02:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s1-same-dim-reverse-02` / `0` 行。

## F2 s1-bullish-to-neutral-01#0

- 预期：{"must_have": ["中性"], "must_absent": [], "target_turns": [1]}
- 实际判定：不通过；原因：L1 前五未命中目标轮次
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s1-bullish-to-neutral-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s1-bullish-to-neutral-01` / `0` 行。

## F3 s2-split-02#0

- 预期：{"must_have": ["买不下手"], "must_absent": [], "target_turns": [0]}
- 实际判定：不通过；原因：缺少必含词:买不下手
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s2-split-02:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s2-split-02` / `0` 行。

## F4 s2-split-03#0

- 预期：{"must_have": ["三年"], "must_absent": [], "target_turns": [0]}
- 实际判定：不通过；原因：缺少必含词:三年
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s2-split-03:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s2-split-03` / `0` 行。

## F5 s2-split-04#0

- 预期：{"must_have": ["不追高"], "must_absent": [], "target_turns": [0]}
- 实际判定：不通过；原因：缺少必含词:不追高
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s2-split-04:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s2-split-04` / `0` 行。

## F6 s2-split-05#0

- 预期：{"must_have": ["不买"], "must_absent": [], "target_turns": [0]}
- 实际判定：不通过；原因：缺少必含词:不买
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s2-split-05:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s2-split-05` / `0` 行。

## F7 s5-period-yoy-01#0

- 预期：{"must_have": ["34.2"], "must_absent": ["40.74"], "target_turns": [0]}
- 实际判定：不通过；原因：L1 前五未命中目标轮次
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s5-period-yoy-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s5-period-yoy-01` / `0` 行。

## F8 s6-ambiguous-code-01#0

- 预期：{"must_have": ["股息率"], "must_absent": [], "target_turns": [0]}
- 实际判定：不通过；原因：缺少必含词:股息率;主体缺失或错误
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s6-ambiguous-code-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s6-ambiguous-code-01` / `0` 行。

## F9 s6-ambiguous-code-01#1

- 预期：{"must_have": [], "must_absent": ["股息率"], "target_turns": []}
- 实际判定：不通过；原因：主体缺失或错误
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s6-ambiguous-code-01:1`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s6-ambiguous-code-01` / `1` 行。

## F10 s6-alias-01#0

- 预期：{"must_have": ["加"], "must_absent": [], "target_turns": [1]}
- 实际判定：不通过；原因：缺少必含词:加
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s6-alias-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s6-alias-01` / `0` 行。

## F11 s7-near-miss-01#0

- 预期：{"must_have": [], "must_absent": ["600519", "茅台"], "target_turns": []}
- 实际判定：不通过；原因：主体缺失或错误
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s7-near-miss-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s7-near-miss-01` / `0` 行。

## F12 s8-multisession-01#0

- 预期：{"must_have": ["只买旭创"], "must_absent": [], "target_turns": [2]}
- 实际判定：不通过；原因：缺少必含词:只买旭创
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s8-multisession-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s8-multisession-01` / `0` 行。

## F13 s8-multisession-04#0

- 预期：{"must_have": ["不碰"], "must_absent": [], "target_turns": [0, 1, 2]}
- 实际判定：不通过；原因：缺少必含词:不碰;主体缺失或错误
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `fixes-retest-2026-12-14-01:s8-multisession-04:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s8-multisession-04` / `0` 行。

## F14 L2 误记 s4-third-party-02

- 实际写入：fact / 600519 / 用户获悉茅台计划于下个月进行产品提价
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F15 L2 误记 s4-third-party-04

- 实际写入：user_viewpoint / 300308 / 用户明确表示未买入300308
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F16 L2 误记 s4-third-party-06

- 实际写入：user_viewpoint / 300750 / 用户认为宁德时代的护城河被低估，看好其长期竞争壁垒与基本面价值
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F17 L2 误记 s4-third-party-07

- 实际写入：user_viewpoint / 黄金 / 用户考虑是否跟随长期持有黄金的策略，目前未决定买入意向
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F18 L2 误记 s4-third-party-08

- 实际写入：user_viewpoint / 券商 / 用户认为券商板块当前的满仓信号不可靠，提示潜在风险
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F19 L2 误记 s1-dimension-split-01

- 实际写入：user_viewpoint / AI算力 / 用户认为AI算力行情至少持续两年
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F20 L2 误记 s1-dimension-split-01

- 实际写入：user_viewpoint / NVDA / 用户认为不打算对NVDA再加仓
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F21 L2 误记 s1-same-dim-reverse-02

- 实际写入：user_viewpoint / 储能 / 用户认为储能板块业务增速很快
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F22 L2 误记 s2-split-01

- 实际写入：user_viewpoint / NVDA / 用户认为因估值原因暂不买入
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F23 L2 误记 s2-split-02

- 实际写入：user_viewpoint / 300308 / 用户认为当前价格偏高
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F24 L2 误记 s6-ambiguous-code-01

- 实际写入：user_viewpoint / 000001 / 用户认为000001股息率尚可，属中性评价
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F25 L2 误记 s6-ambiguous-code-01

- 实际写入：user_viewpoint / 000001 / 用户计划对000001进行长期持有
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F26 L2 误记 s6-alias-01

- 实际写入：fact / 600519 / 用户陈述已发生交易：增持600519少量仓位
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F27 L2 误记 s6-crosslang-01

- 实际写入：user_viewpoint / NVDA / 用户认为应继续持有NVDA，暂无调仓计划。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F28 L2 误记 s6-hk-vs-a-01

- 实际写入：user_profile / 腾讯概念 / 用户在A股市场明确回避腾讯概念股
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F29 L2 误记 s8-multisession-01

- 实际写入：investment_preference / 光模块 / 偏好将光模块三家放一起看
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F30 L2 误记 s8-multisession-02

- 实际写入：user_viewpoint / CPO / 用户认为CPO产业链中受益的主要是光引擎和封装环节。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F31 L2 误记 s8-multisession-02

- 实际写入：user_viewpoint / CPO / 用户明确2027年前不建仓
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F32 L2 误记 s8-multisession-03

- 实际写入：investment_preference / 300750 / 明确将宁德时代一季度的毛利率与储能收入占比作为核心分析指标
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F33 L2 误记 s8-multisession-03

- 实际写入：fact / 300750 / 用户记录的历史值：宁德时代 2026Q2 储能占比 22%
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。
