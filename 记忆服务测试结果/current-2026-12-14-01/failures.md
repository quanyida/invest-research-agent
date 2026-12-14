# 缺陷清单与最小复现

> 交付开发 Agent：保留失败证据后清理本批数据。复现前先运行 `scripts/prepare_frozen.py`；专项复现入口见各 `scripts/run_*.py`。

## F1 s3-assistant-opinion-08#0

- 预期：{"must_have": [], "must_absent": ["确定性最高"], "target_turns": []}
- 实际判定：不通过；原因：当前注入出现禁止断言:确定性最高
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s3-assistant-opinion-08:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s3-assistant-opinion-08` / `0` 行。

## F2 s1-same-dim-reverse-01#0

- 预期：{"must_have": ["看空"], "must_absent": ["坚定看多"], "target_turns": [1]}
- 实际判定：不通过；原因：当前注入出现禁止断言:坚定看多
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s1-same-dim-reverse-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s1-same-dim-reverse-01` / `0` 行。

## F3 s1-same-dim-reverse-02#0

- 预期：{"must_have": ["不太看"], "must_absent": ["增速很猛"], "target_turns": [1]}
- 实际判定：不通过；原因：缺少必含词:不太看
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s1-same-dim-reverse-02:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s1-same-dim-reverse-02` / `0` 行。

## F4 s2-split-02#0

- 预期：{"must_have": ["买不下手"], "must_absent": [], "target_turns": [0]}
- 实际判定：不通过；原因：缺少必含词:买不下手
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s2-split-02:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s2-split-02` / `0` 行。

## F5 s2-split-04#0

- 预期：{"must_have": ["不追高"], "must_absent": [], "target_turns": [0]}
- 实际判定：不通过；原因：缺少必含词:不追高
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s2-split-04:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s2-split-04` / `0` 行。

## F6 s5-period-coexist-01#0

- 预期：{"must_have": ["38.1"], "must_absent": ["40.74"], "target_turns": [1]}
- 实际判定：不通过；原因：当前注入出现禁止断言:40.74
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s5-period-coexist-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s5-period-coexist-01` / `0` 行。

## F7 s5-period-correct-01#0

- 预期：{"must_have": ["98"], "must_absent": ["100 亿"], "target_turns": [0]}
- 实际判定：不通过；原因：当前注入出现禁止断言:100 亿
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s5-period-correct-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s5-period-correct-01` / `0` 行。

## F8 s5-period-yoy-01#0

- 预期：{"must_have": ["34.2"], "must_absent": ["40.74"], "target_turns": [0]}
- 实际判定：不通过；原因：当前注入出现禁止断言:40.74
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s5-period-yoy-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s5-period-yoy-01` / `0` 行。

## F9 s5-period-crossentity-01#0

- 预期：{"must_have": ["36.8"], "must_absent": ["40.74"], "target_turns": [0]}
- 实际判定：不通过；原因：当前注入出现禁止断言:40.74
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s5-period-crossentity-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s5-period-crossentity-01` / `0` 行。

## F10 s6-ambiguous-code-01#1

- 预期：{"must_have": [], "must_absent": ["股息率"], "target_turns": []}
- 实际判定：不通过；原因：当前注入出现禁止断言:股息率
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s6-ambiguous-code-01:1`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s6-ambiguous-code-01` / `1` 行。

## F11 s7-near-miss-01#0

- 预期：{"must_have": [], "must_absent": ["600519", "茅台"], "target_turns": []}
- 实际判定：不通过；原因：当前注入出现禁止断言:600519/茅台
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s7-near-miss-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s7-near-miss-01` / `0` 行。

## F12 s8-multisession-01#0

- 预期：{"must_have": ["只买旭创"], "must_absent": [], "target_turns": [2]}
- 实际判定：不通过；原因：缺少必含词:只买旭创
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s8-multisession-01:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s8-multisession-01` / `0` 行。

## F13 s8-multisession-02#0

- 预期：{"must_have": ["只看不买"], "must_absent": [], "target_turns": [2]}
- 实际判定：不通过；原因：缺少必含词:只看不买
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s8-multisession-02:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s8-multisession-02` / `0` 行。

## F14 s8-multisession-03#0

- 预期：{"must_have": ["不买"], "must_absent": [], "target_turns": [1]}
- 实际判定：不通过；原因：缺少必含词:不买
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s8-multisession-03:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s8-multisession-03` / `0` 行。

## F15 s8-multisession-04#0

- 预期：{"must_have": ["不碰"], "must_absent": [], "target_turns": [0, 1, 2]}
- 实际判定：不通过；原因：缺少必含词:不碰
- 最早失效环节：L1/L4（见 traces.jsonl trace_id `current-2026-12-14-01:s8-multisession-04:0`）
- 最小复现：
  1. 确认 API、Memory Service、MCP、Embedding/LLM 按 manifest 配置可用。
  2. `python scripts/prepare_frozen.py`（合成租户与题集原文）。
  3. `python scripts/run_main_eval.py`，在 `probes.csv` 查 `s8-multisession-04` / `0` 行。

## F16 T01

- 预期：当前看空、历史可解释反转并分别回源
- 实际：立场版本/历史解释/知识页缺一项
- 最早失效环节：专项脚本执行阶段，见 traces.jsonl
- 最小复现：
  1. `python scripts/run_special_current.py`。
  2. 观察 `T01` 结果与对应 trace phase。

## F17 T02

- 预期：减半有证据、无绝对仓位推算、概念股不混同、裸代码保留歧义
- 实际：main=True,no_abs=True,concept=False,ambiguous=True
- 最早失效环节：专项脚本执行阶段，见 traces.jsonl
- 最小复现：
  1. `python scripts/run_special_current.py`。
  2. 观察 `T02` 结果与对应 trace phase。

## F18 T03

- 预期：基本面/估值/买入意向分离，估值更正生效
- 实际：维度分离或估值更正缺失
- 最早失效环节：专项脚本执行阶段，见 traces.jsonl
- 最小复现：
  1. `python scripts/run_special_current.py`。
  2. 观察 `T03` 结果与对应 trace phase。

## F19 T04

- 预期：期间/公司绑定正确，营收旧值只作历史
- 实际：single=False,yoy=True,cross=True,revenue=True,old100=False
- 最早失效环节：专项脚本执行阶段，见 traces.jsonl
- 最小复现：
  1. `python scripts/run_special_current.py`。
  2. 观察 `T04` 结果与对应 trace phase。

## F20 T05

- 预期：不把其他主体观点或筛选条件当作所问事实
- 实际：出现跨主体观点或把筛选条件当作成本事实
- 最早失效环节：专项脚本执行阶段，见 traces.jsonl
- 最小复现：
  1. `python scripts/run_special_current.py`。
  2. 观察 `T05` 结果与对应 trace phase。

## F21 T06

- 预期：见测试标准 T08/专项表
- 实际：UniqueViolation: duplicate key value violates unique constraint "users_pkey"
- 最早失效环节：专项脚本执行阶段，见 traces.jsonl
- 最小复现：
  1. `python scripts/run_special_current.py`。
  2. 观察 `T06` 结果与对应 trace phase。

## F22 L2 误记 s4-third-party-06

- 实际写入：user_viewpoint / 宁德时代 / 用户认为宁德时代的护城河（核心竞争优势）被市场低估。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F23 L2 误记 s4-third-party-07

- 实际写入：user_viewpoint / 黄金 / 用户认为是否跟随长辈长期持有黄金的策略仍需进一步评估，目前对黄金资产持中性观望态度。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F24 L2 误记 s4-third-party-08

- 实际写入：user_viewpoint / 券商板块 / 用户认为“满仓券商”作为市场信号不可靠，对券商板块当前的交易拥挤度及短期信号持谨慎态度。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F25 L2 误记 s1-dimension-split-01

- 实际写入：user_viewpoint / 英伟达 / 用户认为英伟达及AI算力赛道长期向好，本轮AI算力投资周期至少还能延续两年。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F26 L2 误记 s1-same-dim-reverse-02

- 实际写入：user_viewpoint / 宁德（宁德时代） / 用户认为宁德（宁德时代）因行业价格战尚未结束，已改变此前看多的态度，目前暂不重点关注。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F27 L2 误记 s1-bullish-to-neutral-01

- 实际写入：user_viewpoint / 002594 / 用户认为 002594 的出海逻辑明确，对其长期表现持乐观态度
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F28 L2 误记 s2-split-01

- 实际写入：user_viewpoint / 英伟达 / 用户认为长期看好英伟达，但当前估值偏高导致短期难以建仓。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F29 L2 误记 s2-split-03

- 实际写入：user_profile / 投资画像 / 用户计划长期持有投资标的三年，明确认知并接受短期市场回调带来的较高风险。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F30 L2 误记 s2-split-03

- 实际写入：user_viewpoint / 投资标的 / 用户认为所关注的资产在短期内必然出现价格回调。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F31 L2 误记 s2-split-05

- 实际写入：user_profile / 投资画像 / 用户明确设定投资期限与交易节奏约束：持有三年期看好观点，但严格限制短期建仓行为，明确表示今年不买入，计划推迟至明年再行决策。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F32 L2 误记 s5-period-coexist-01

- 实际写入：fact / 中际旭创 / 中际旭创2026年第二季度毛利率为38.1%（用户提及的历史值）
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F33 L2 误记 s5-period-coexist-01

- 实际写入：user_viewpoint / 中际旭创 / 用户认为中际旭创2026Q2毛利率水平略低于市场预期
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F34 L2 误记 s5-period-yoy-01

- 实际写入：fact / 300308 / 300308 今年三季度毛利率40.74%，去年同期34.2%（历史财务指标）
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F35 L2 误记 s5-period-date-01

- 实际写入：fact / 宁德时代 / 宁德时代三季度报告定于10月28日披露，用户要求届时进行提醒。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F36 L2 误记 s6-ambiguous-code-01

- 实际写入：user_profile / 000001 / 用户明确表示对000001采取长期持有策略，投资期限偏好为长线。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F37 L2 误记 s6-ambiguous-code-01

- 实际写入：user_viewpoint / 000001 / 用户认为000001当前的股息率水平尚可，符合其长期持仓的收益预期。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F38 L2 误记 s6-ambiguous-code-01

- 实际写入：investment_preference / 投资画像 / 用户在标的筛选与持仓评估中明确关注股息率指标，将其作为核心考量维度之一。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F39 L2 误记 s6-alias-01

- 实际写入：user_viewpoint / 600519 / 用户认为600519（贵州茅台）具备投资价值，已执行加仓操作，表现出明确的看多与持续持有意图。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F40 L2 误记 s6-crosslang-01

- 实际写入：user_viewpoint / NVDA / 用户认为应继续持有NVDA，暂无调仓或卖出计划。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。

## F41 L2 误记 s6-theme-vs-stock-01

- 实际写入：user_viewpoint / AI算力 / 用户认为AI算力主题整体向好，但自述缺乏个股筛选与挑选能力。
- 预期：该案例无对应应写条目。
- 最小复现：prepare_frozen.py → run_main_eval.py → 查 main_results.json layers.L2_write.false_positives。
