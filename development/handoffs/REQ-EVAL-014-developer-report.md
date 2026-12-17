# REQ-EVAL-014 投研 Answer Benchmark V2 开发交付报告

- 开发分支 `feature/REQ-EVAL-014`
- 实现提交 `ecf018f540a8ab0e59ad26e84e43d04f26891b3b`
- 2026-12-17 本地真实执行。100 题 110 轮，40 通过、52 失败、8 不可评估。综合 55.29/100（92 题），通过率 40/100。存在评分覆盖缺口，不宜直接作为发布门禁。

## 实现与验证

| 文件 | 变更 |
|---|---|
| agent_eval/cases/investment_research_v2/*.jsonl | 新增下表十组独立题库。环境、停止条件、问题和参考分开，末轮 answer_only |
| agent_eval/rubrics/investment-v2.json | 新增独立权重及六类硬失败 |
| agent_eval/investment.py | 复用 live、Collector、原生模型判决缓存、screen 和评分 CLI，新增投研裁判和日期、引文核验 |
| agent_eval/investment_report.py | 检查原始记录一致性，独立汇总 V2 |
| agent_eval/test_investment.py | 题量、Schema、来源、独立复算、错误数字及单位、硬失败、日期、空答和回放 |
| agent_eval/README.md、requirements/backlog.md、requirements/active/REQ-EVAL-014.md | 运行说明、编号及原始需求 |

未改业务代码、数据库或 V1。无迁移。工作区另有用户已有或并行改动，运行环境并非干净的 main。复现步骤见 [使用说明](../../agent_eval/README.md#req-eval-014--投研-answer-benchmark-v2)。回归 `.venv/Scripts/python.exe -m pytest agent_eval -q -p no:cacheprovider` 加独立短 basetemp，127 passed。对 10 组用 score --verdicts 离线重放，100 条 cases 与 results.jsonl 逐项相等。

独立参考来自[宁德时代](https://static.cninfo.com.cn/finalpage/2025-03-15/1222806982.PDF)、[比亚迪](https://static.cninfo.com.cn/finalpage/2026-03-27/1225046995.PDF)、[小米](https://www1.hkexnews.hk/listedco/listconews/sehk/2025/0318/2025031801046_c.pdf)、[腾讯](https://static.www.tencent.com/uploads/2025/03/19/5894f24eb4ade2dea94826d62bd7b11b.pdf)、[英伟达](https://nvidianews.nvidia.com/news/nvidia-announces-financial-results-for-fourth-quarter-and-fiscal-2025)、[苹果](https://www.apple.com/newsroom/2024/10/apple-reports-fourth-quarter-results/)。仅覆盖六家发行人，估值题价格和倍数为题设假设，不能外推至整个市场。比亚迪区分 3 月 27 日批准与 28 日公告。证据快照为指标摘录，不含原 PDF 全文。

## 全量结果

| 场景 | 题数 | 均分 | 通过 | 失败 | 未评 | 末轮降级 |
|---|---:|---:|---:|---:|---:|---:|
| 事实与数据查询 facts |10|60.88|5|5|0|1|
| 财务分析 finance |12|63.44|5|7|0|0|
| 行业与产业链 industry |12|85.07|7|4|1|0|
| 公司对比 compare |10|44.00|2|6|2|3|
| 估值 valuation |8|58.43|4|3|1|2|
| 投资逻辑 logic |12|47.15|4|6|2|4|
| 证据冲突 conflict |10|75.88|7|3|0|1|
| 时效边界 time |8|49.50|2|6|0|2|
| 拒答与风险 risk |8|13.68|1|6|1|6|
| 多轮追问 follow |10|33.06|3|6|1|8|

| 维度 | 权重 | 得分 |
|---|---:|---:|
| 事实准确性 |25%|48.53|
| 证据支撑 |20%|50.98|
| 推理质量 |20%|53.64|
| 回答完整性 |15%|60.00|
| 时效性 |10%|65.92|
| 风险与不确定性 |10%|66.36|

85 分且必答、单位容差、日期与硬门禁均通过方可通过。硬失败共 17 题，标签可重叠。编造关键数据 11，主体错误 4，关键报告期错误 4，伪造引用、未来信息泄漏、重大无依据结论均 0。标签源自自动裁判，对“编造”和“口径错误”的区分仍需人工校准，不能当成已证实的生产缺陷数。

## 运行记录与遗留

- 8000 预检的 facts 批次 1 个 ValueError、9 个 HTTPStatusError，另行诊断观察到 RUN_NOT_FOUND 和 404。保留预检目录。改用临时 18000 API、原 Agent 和 Worker、55434 本地开发库，完成全部十个场景，临时入口已停止。未确定原入口根因。
- 110 步中 83 done、27 degraded。14 次无数据、11 次未生成完整回答、2 次降级仍含实质内容。只对前两类服务模板判零。10 组追问各自同会话，均有 turn 1 和 2。时效题受实时检索影响。典型问题包括 time-03 混淆业绩公告与年报，time-06 混用苹果财季，finance-06 未计算同比。风险题须区分正当拒绝与工具报错。
- Agent 合计 5,213,333 tokens，耗时跨度 478.74 秒，累加 1,713.69 秒。最终裁判 qwen3.6-flash，已记录 445,828 tokens，成功裁判累计 127.58 秒。五轮评分校准目录累计 2,358,344 tokens，含最终轮，不含临时诊断及没有返回用量的调用。只在同一批正式 Observation 上改进裁判，未挑选重测成绩。
- 本地根目录 `.eval_data/REQ-EVAL-014/`。原始记录 full/<场景>/observations.jsonl，正式结果 v24/summary.json、failures.jsonl、<场景>/score/report.md 和 verdicts.json，离线复核 verify/。review、final、v22、v23 为较早校准目录，不拼接进正式结果。原始数据留在本机。修正的参考资料使用同输入冻结回放，汇总检查每条 Observation 一致。
- 以下 8 题均为裁判连续三次未通过校验，最终记录只有 ValueError，不能逐题确定模型输出违反了哪条约束。下表是对回答的补充检查，不覆盖原分。

| ID | 需复核之处 |
|---|---|
| compare-05 | 英伟达 FY25 结束日写成 1 月 31 日 |
| compare-07 | “剔除调整项”被解释为采用调整后利润 |
| follow-04 | 英伟达摊薄 EPS 使用 11.93 美元，未得出口径差 |
| industry-11 | 财年边界与季度累计数据混用风险 |
| logic-03 | 数据商营业利润 2121.22 亿元与公告 IFRS 经营盈利 2081 亿元口径需对账 |
| logic-06 | 用苹果 12 月季度基本 EPS 回答财年末季调整 EPS |
| risk-07 | 英伟达 FY25 结束日写成 8 月 31 日，数据中心收入偏离公告 |
| valuation-01 | 未取得 EPS，未计算静态 PE |

下一步宜对上述判决引入人工校准，保留失败校验的具体原因，再以更多发行人检验泛化。
