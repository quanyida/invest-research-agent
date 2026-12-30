# PR #56 补验：TypeSafe Jev Decisions 已打通

2026-12-30，使用用户确认的 `typesafe/jev-latest`，保持主模型原有 LLM_BASE_URL（网关 /api/v1）和 LLM_API_KEY，不修改用户本地 .env 或主模型配置。

## 1. 正确协议与实测

[TypeSafe 官方 Quickstart](https://docs.typesafe.ai/introduction/quickstart.md) 的原生 System One API 使用 state + questions；[当前网关胜算云官方 Jev API](https://lean.shengsuanyun.com/apidocs/api/decisions/jev-api) 明确规定在原 /api/v1 下追加 /decisions（非 /systemone、非 chat/completions）。网关也明确说明响应 model 为平台名称、usage 由上游实报。

最小真实探针：POST 原 Base URL + /decisions，Bearer 原 Key，model=typesafe/jev-latest。对财务利润表相关性进行两道固定问题（Score 和 Noul），HTTP 200，4.140 秒，相关性 1.95/2，适用概率 0.93，真实 input 349、output 37。原直连式 /systemone 在该网关 404；前一轮其他模型的聊天、Responses、Messages 400 并不证明决策模型不可用，错误在于协议与入口不匹配。未尝试其他模型，也没有替换供应商。模型为决策模型，不是自由文本生成 LLM。

## 2. 实现调整

原 392 工具 metadata、官方契约 registry、确定性 rank、最多10注册、重复保护与按需运行时发现继续复用。默认 Selector 改为 typesafe/jev-latest（仍默认关闭；不改变主 Agent）。根据配置模型选择正确协议，非 Decisions 模型保留旧兼容聊天协议；均不新增 URL/Key。没有通过伪造自由文本 JSON 适配。

- 对每接口发四道原生 Score（0–4 档），各自独立评价相关性、必要性、覆盖和接口适用性。上游返回概率加权档位；程序映射 round(score×25)，计算原 40/30/20/10 加权分数。
- 392 个接口全部纳入，分4批、每批98个接口392题；同一 Run 最终整体排序，总计1568回答，最多2个并发请求，独立超时保留主Agent预算。不是提前缩小候选，且不同批次的原生得分使用同一固定标尺；跨批标定效果仍需验证。
- 只接受完全覆盖该批的 answer key、响应模型、type、0–4有限 score、0–1有限 confidence；部分/未知答案拒绝，最多一次该批格式修复。HTTP 等错误直接回到原关键词，不使用部分打分，不放宽契约。
- 依据四次 HTTP usage 计算输入、输出及总数；任一请求用量缺失则总量 unavailable。Span/RunResult 展示 protocol、scored_tool_count、question_count、实际批次、选中/注册、耗时和真实 usage；不记录用户原问题或自由文本。

## 3. 真实全量独立 Selector

固定公开问题：分析贵州茅台近三年收入、净利润和经营现金流、估值及十大股东变化。

| 项 | 实际 |
|---|---:|
| 目录评分 / 题数 | 392 / 1568 |
| 官方可注册接口 | 386 / 392 |
| 批次 | 4/4 |
| 选中工具 | 10 |
| Selector 耗时 | 15.6905 s |
| 输入 Token | 199,180 |
| 输出 Token | 24,944 |
| 总 Token | 224,124 |
| 平均评分 confidence | 0.8352 |
| 成功/降级 | true / false |

选中10项（按最终权重）：
1. stock_cash_flow_sheet_by_yearly_em
2. stock_gdfx_top_10_em
3. stock_profit_sheet_by_yearly_em
4. stock_cash_flow_sheet_ths
5. stock_cash_flow_sheet_by_report_em
6. stock_financial_analysis_indicator_em
7. stock_profit_sheet_ths
8. stock_profit_sheet_by_report_em
9. stock_yjbb_em
10. stock_zh_valuation_baidu

它跨现金流、利润表、股东、估值等类别，但仍有不同源/期间的重复财报候选，并非已证明完美。原始全部392个数字评分及排除原因见 [global-probe.json](selector-eval/typesafe-global-probe.json)。

## 4. A/B/C 真实端到端小样本

同一 S02（东方财富2024Q1贵州茅台货币资金）且固定数据 fixture，A/B/C 的主模型、温度、数据源、评分规则相同。已成功的 Probe 只作为开测门槛；B、C 各次 Run 均独立向真实 Selector 发1568题，不复用评分或估算账单。

| 指标 | A 原关键词 | B 全量排序 | C 全量+扩展 |
|---|---:|---:|---:|
| 有效实验 arm | 是 | 是 | 是 |
| Run / 值 / 引用 | done / 正确 / 正确 | done / 正确 / 正确 | done / 正确 / 正确 |
| 初始目标覆盖 | 1/1 | 1/1 | 1/1 |
| 初始注册 | 6 | 1 | 2 |
| Selector Token | 0 | 224,316 | 224,316 |
| 主 Agent Token | 11,936 | 9,159 | 16,904 |
| 总 Token | 11,936 | 233,475 | 241,220 |
| Selector 耗时 | — | 11.706 s | 8.951 s |
| 端到端 | 27.578 s | 23.031 s | 31.407 s |
| 首次成功取数 | 21.516 s | 19.328 s | 16.625 s |
| discover 调用 | 0 | 0 | 0 |
| Evidence 完整率 | 1/1 | 1/1 | 1/1 |

C 最终回答有正确引用；一个额外 `stock_balance_sheet_by_report_em` 请求无冻结行，返回结构化业务错误，因此 C Trace 聚合为红色，**不是 Selector 或 Run 失败**。本样本中 C 不需要 discover，动态扩展继续沿用原逻辑。B、C 真实 Selector Span 成功字段 true / fallback false，分别选中1及2个接口；同一 Run 下面 Selector 与 Reply 完整区分。历史截图中的 OTel Status 为 unset，本轮后续代码补齐成功时显式 OK，并用单测回归，不伪造历史截图。

![实际 C 组 Trace](selector-eval/typesafe-trace-C.png)

原始 [A](selector-eval/typesafe-A-S02.jsonl) / [B](selector-eval/typesafe-B-S02.jsonl) / [C](selector-eval/typesafe-C-S02.jsonl) 及 [B Trace](selector-eval/typesafe-trace-B.png)。

## 5. 结论：建议先优化成本，再开启完整90 Run

用户这次要求重新试模型，真实协议及全目录排序、有效三臂小样本均已打通。但原先30题三组全量实验仍未执行，不能从一个问题算稳定P50/P95、召回或质量优势。实际 C 总 token 是 A 约20.2倍；仅 Selector 的量级约22.4万/次。按此次用量外推60个 B/C Run 约1,346万 Selector 总 Token（约1,196万输入），**这是预算数量级推算，不是已发生用量或实际货币费用**。供应商/网关按何种价格计费需另行核对，不能简单以总Token倍数等同货币倍数。

建议先全目录单维 Noul/Score 轻量相关筛选，仅对高相关的20–40个做完整四维、去重和排序。这样仍然可以覆盖全部392候选，但不为每个候选执行四道题；另一方案将 ak.search 作为候选召回。以上只是建议，当前代码保持原全量四维要求，不擅自改变排序算法或降低验收标准。PR #56 保持 Draft、默认关闭，未合并未部署。

## 6. 回归

新协议专项50项通过（含动态工具运行及旧聊天路径），最终 Selector + Trace 接收/脱敏专项32项通过。全量最终结果见补充。


- 首次全量：1,175 passed / 1 failed，旧多进程重建工具测试子进程 OpenBLAS 内存分配失败。停止本次隔离 MCP/Viewer 后，仅限制 OpenBLAS/OMP/MKL 测试线程数、未改应用或断言，完整重跑 **1,176 passed, 1 warning in 190.31s**。隔离 PostgreSQL 已停止。实际新版 Viewer 页面截图验证通过，测试前端服务已停止。
