# PR #56 第二轮：按明确数据需求发现与精排

基于 ae37f2e，仍在同一 Draft，不合并、不部署。旧 A/B/C（90条）原样保留；本轮另存真实 C 回归 30 条和 S18/S19 小样。

## P0：先诊断再开发

原题/Gold 与全部历史候选、四维分数、注册事件、模型轮次、实际数据调用、完整历史 Trace，以及同版本 ak.search() 原查询确定性重放分别保存在下列证据。原始 UI Trace 特意不记录用户原文和工具参数；旧 discover 的原始 query 不可恢复，因此明确标记 unavailable，不用推测替代。新 Eval 仅在公开固定测试环境记录实际 query 与每次官方搜索结果。

### S18

逐项查询贵州茅台不同研究维度，各事实提供原单位和对应引用。查询东方财富沪深A股2024年一季度资产负债表中贵州茅台（600519）的货币资金（指定接口 stock_zcfz_em）。回答只报告所查值，单位元，并在该事实后附数据来源引用。 查询东方财富2025年底个股商誉减值明细中贵州茅台（600519）的商誉金额。回答只报告所查值，单位元，并在该事实后附数据来源引用。 查询东方财富沪深A股2021年年报预约披露时间中贵州茅台（600519）的首次预约披露日（指定接口 stock_yysj_em）。回答只报告所查值，并在该事实后附数据来源引用。

Gold（固定测试数据，非现实公司的实际财务数值）：
- `stock_zcfz_em` {'date': '20240331'} / 资产-货币资金 = 107.11 / {'股票代码': '600519'}
- `stock_sy_jz_em` {'date': '20251231'} / 商誉 = 114.22 / {'股票代码': '600519'}
- `stock_yysj_em` {'symbol': '沪深A股', 'date': '20211231'} / 首次预约时间 = 2022-04-17 / {'股票代码': '600519'}

历史 Trace ID：ad2009f3f86878ae16926446f47a35c7。同版本完整复现候选：True。[完整链路、原始 Top20、评分、注册与搜索重放](selector-eval/coverage-before-S18.json)。

旧 Top20：stock_zcfz_em, stock_yysj_em, stock_zcfz_bj_em, stock_lhb_stock_detail_date_em, stock_zh_a_hist_sina, stock_zh_a_hist_min_em, stock_zh_a_spot_em, stock_zh_a_gbjg_em, stock_zh_a_new_em, stock_zh_ab_comparison_em, stock_hsgt_hist_em, stock_zh_dupont_comparison_em, stock_zh_valuation_comparison_em, stock_hsgt_fund_flow_summary_em, stock_zdhtmx_em, stock_research_report_em, stock_sy_yq_em, stock_news_em, stock_xgsglb_em, stock_zh_a_hist_em。

Jev 选中：stock_sy_yq_em 90.0 (R/N/C/S=[90, 96, 78, 96]), stock_zcfz_em 88.7 (R/N/C/S=[92, 96, 69, 93]), stock_yysj_em 88.1 (R/N/C/S=[91, 92, 74, 93])。

目标商誉接口 `stock_sy_jz_em` 确实存在、官方契约已核验，通过当前 386 个接口注册白名单。其原子字段为“商誉”（个股商誉减值明细），不是 `stock_sy_yq_em` 的“最新一期商誉”（商誉减值预期明细/预计利润范围）。后者不等价。具体 targeted official search “个股商誉减值明细”返回正确接口第1名、匹配分35.1。旧完整问题搜索也返回正确接口，但最终候选没有它：
- `stock_zcfz_em`：正确接口原始位置/匹配分 未进入本次官方结果。
- `stock_yysj_em`：正确接口原始位置/匹配分 未进入本次官方结果。
- `逐项查询贵州茅台不同研究维度`：正确接口原始位置/匹配分 未进入本次官方结果。
- `各事实提供原单位`：正确接口原始位置/匹配分 未进入本次官方结果。
- `对应引用`：正确接口原始位置/匹配分 未进入本次官方结果。
- `查询东方财富沪深A股2024年一季度资产负债表中贵州茅台（600519）的货币资金（指定接口 stock_zcfz_em）`：正确接口原始位置/匹配分 [(25, 43.6)]。
- `逐项查询贵州茅台不同研究维度，各事实提供原单位和对应引用。查询东方财富沪深A股2024年一季度资产负债表中贵州茅台（600519）的货币资金（指定接口 stock_zcfz_em）。回答只报告所查值，单位元，并在该事实后附数据来源引用。 查询东方财富2025年底个股商誉减值明细中贵州茅台（600519）的商誉金额。回答只报告所查值，单位元，并在该事实后附数据来源引用。 查询东方财富沪深A股2021年年报预约披露时间中贵州茅台（600519）的首次预约披露日（指定接口 stock_yysj_em）。回答只报告所查值，并在该事实后附数据来源引用。`：正确接口原始位置/匹配分 [(6, 118.8)]。

旧 `official.discover` 仅取前4个分句，且先填精确名称/整题/类别多样性，再跨池填满，格式句也占搜索池。两题正确接口分数都高于原 0.45 相对阈值；S18 完整问题原始第6名（118.8，阈值62.64），S19 原始第2名（50.8，阈值23.04）。跨池类别优先阶段中，financial_reference 类别分别已被 stock_zh_dupont_comparison_em、stock_sy_profile_em 占用，而正确接口被跳过，20个位置先被其他池填满。不是接口不存在，也不是低分或官方契约不通过。因此属于 B（官方返回但应用召回候选丢失的子类），不是 A/C/G。正确接口未进入 Top20，Jev 未收到其元数据，无分数、未参与 Top5，不能声称被 Jev 评低。错误接口被评分并注册成功，执行失败，不能满足目标字段。
S18 实际成功获取货币资金和首次预约日，错误调用 `stock_sy_yq_em` 两次均 bad_request。无任何 runtime discover 事件：E（已知数据缺口未触发），最终商誉未取得。

### S19

逐项查询贵州茅台不同研究维度，各事实提供原单位和对应引用。查询东方财富沪深A股2024年一季度利润表中贵州茅台（600519）的净利润。回答只报告所查值，单位元，并在该事实后附数据来源引用。 查询东方财富2025年底个股商誉减值明细中贵州茅台（600519）的商誉金额。回答只报告所查值，单位元，并在该事实后附数据来源引用。 查询东方财富从2026年11月1日起的机构调研统计中贵州茅台（600519）的接待机构数量。回答只报告所查值，单位家，并在该事实后附数据来源引用。

Gold（固定测试数据，非现实公司的实际财务数值）：
- `stock_lrb_em` {'date': '20240331'} / 净利润 = 109.48 / {'股票代码': '600519'}
- `stock_sy_jz_em` {'date': '20251231'} / 商誉 = 114.22 / {'股票代码': '600519'}
- `stock_jgdy_tj_em` {'date': '20261101'} / 接待机构数量 = 142.66 / {'代码': '600519'}

历史 Trace ID：4c1c339a7e010789507fd666df7f8959。同版本完整复现候选：True。[完整链路、原始 Top20、评分、注册与搜索重放](selector-eval/coverage-before-S19.json)。

旧 Top20：stock_research_report_em, stock_zh_a_spot_em, stock_lrb_em, stock_zh_a_hist_em, stock_zh_a_hist_min_em, stock_zh_a_gbjg_em, stock_zh_a_st_em, stock_zh_a_new_em, stock_ebs_lg, stock_sy_profile_em, stock_notice_report, stock_hsgt_hist_em, stock_zh_ab_comparison_em, stock_sy_yq_em, stock_xgsglb_em, stock_profit_sheet_by_quarterly_em, stock_zh_a_stop_em, stock_profit_sheet_by_report_em, stock_profit_sheet_by_yearly_em, stock_profit_sheet_by_report_delisted_em。

Jev 选中：stock_sy_yq_em 85.1 (R/N/C/S=[89, 91, 67, 88]), stock_lrb_em 81.2 (R/N/C/S=[84, 88, 62, 88]), stock_profit_sheet_by_quarterly_em 72.5 (R/N/C/S=[79, 70, 60, 79]), stock_profit_sheet_by_report_em 72.5 (R/N/C/S=[80, 67, 60, 84])。

目标商誉接口 `stock_sy_jz_em` 确实存在、官方契约已核验，通过当前 386 个接口注册白名单。其原子字段为“商誉”（个股商誉减值明细），不是 `stock_sy_yq_em` 的“最新一期商誉”（商誉减值预期明细/预计利润范围）。后者不等价。具体 targeted official search “个股商誉减值明细”返回正确接口第1名、匹配分35.1。旧完整问题搜索也返回正确接口，但最终候选没有它：
- `逐项查询贵州茅台不同研究维度`：正确接口原始位置/匹配分 未进入本次官方结果。
- `各事实提供原单位`：正确接口原始位置/匹配分 未进入本次官方结果。
- `对应引用`：正确接口原始位置/匹配分 未进入本次官方结果。
- `查询东方财富沪深A股2024年一季度利润表中贵州茅台（600519）的净利润`：正确接口原始位置/匹配分 未进入本次官方结果。
- `逐项查询贵州茅台不同研究维度，各事实提供原单位和对应引用。查询东方财富沪深A股2024年一季度利润表中贵州茅台（600519）的净利润。回答只报告所查值，单位元，并在该事实后附数据来源引用。 查询东方财富2025年底个股商誉减值明细中贵州茅台（600519）的商誉金额。回答只报告所查值，单位元，并在该事实后附数据来源引用。 查询东方财富从2026年11月1日起的机构调研统计中贵州茅台（600519）的接待机构数量。回答只报告所查值，单位家，并在该事实后附数据来源引用。`：正确接口原始位置/匹配分 [(2, 50.8)]。

旧 `official.discover` 仅取前4个分句，且先填精确名称/整题/类别多样性，再跨池填满，格式句也占搜索池。两题正确接口分数都高于原 0.45 相对阈值；S18 完整问题原始第6名（118.8，阈值62.64），S19 原始第2名（50.8，阈值23.04）。跨池类别优先阶段中，financial_reference 类别分别已被 stock_zh_dupont_comparison_em、stock_sy_profile_em 占用，而正确接口被跳过，20个位置先被其他池填满。不是接口不存在，也不是低分或官方契约不通过。因此属于 B（官方返回但应用召回候选丢失的子类），不是 A/C/G。正确接口未进入 Top20，Jev 未收到其元数据，无分数、未参与 Top5，不能声称被 Jev 评低。错误接口被评分并注册成功，执行失败，不能满足目标字段。
S19 初始仅覆盖利润表一项需求，重复预测商誉错误，补充发现只为机构调研，新增 `stock_jgdy_tj_em`、`stock_lhb_jgmmtj_em`、`stock_gpzy_distribute_statistics_bank_em`、`stock_zh_a_new_em`，正确机构数据成功，未针对商誉继续扩展。E（商誉缺口）成立，机构发现成功，不能笼统说运行时搜索失败。历史精确 query 未保存，只能依据真实候选与执行断定搜索结果。

## P1/P2/P3：最小改造

旧：整题+最多4个分句的官方搜索 → 跨类别填满20 → Jev四维→Top5 → 运行时整块/具体 query 原搜索。

新：在 selector opt-in 时，仅将问题中的明确需求句与列表分池（过滤独立输出格式句，使用真实 Catalog 的数据集尾部标签做针对性补搜，正确解析显式接口），每池使用原 AKShare ak.search()，轮询分配至最多20，去重、不强凑；Jev 保留40/30/20/10排序和70阈值，优先覆盖各需求池，每池竞争合格候选，不机械补满5。未覆盖的需求仍允许扩展。没有新增服务、搜索引擎或 LLM 调用。

- 旧 C 在 S18/S19 失去一个实际数据集（非单纯阈值问题），S13 能在候选里选择正确商誉。用真实四维分数核对：旧C有评分的必要目标47项，R/N/C/S均值93.4/95.3/77.6/92.0，最低74/86/55/66；评分目标47/47均被选择，无一因阈值/去重淘汰，成功Jev请求内有12项正确目标缺席候选。新C2已评分目标52项，四维均值94.8/96.5/79.8/92.8、最低83/91/61/63，52/52均选中，成功Jev中0项必要目标缺席。覆盖度单维低于necessity不等于综合低分；目前主因是候选遗漏，不是全局阈值或保守精排。因此保留70，不人为下调或增加Top5。输入精简来自按需少候选、描述内重复段消除、现有参数/字段预览，不牺牲字段契约。历史上下文至多3条，单次请求共享，不再在每个候选重复传入。

- 运行时 `discover_financial_tools(query)` Schema 不变。限定为具体缺失字段/口径/市场；若原接口失败或返回字段不符，应定向搜索替代；已有合适工具时直接调用，不重搜整题。新分池在运行时同样使用真实官方搜索；若最匹配接口已经注册且未声明替代原因，返回已有工具提醒，而不注册明显重复备选。仍允许明确失败、追加维度、缺字段及交叉验证。保留14上限、每轮4和最多初始5。所有注册仍只使用官方契约及 Toolkit.add_tool()。A/关闭 selector 的旧流程保留。这不是强制 plan，也不改变 Agent Loop。

- 无固定公司/财务题名称硬编码。自然语言需求拆分为启发式，不能保证任意复杂语义、多主体验证等全部正确。针对无法可靠识别的文本仍用原词官方搜索，保留扩展能力。

## P4 独立 Tool Discovery Eval

[30题需求规格](../agent_eval/cases/dynamic_akshare/tool_discovery_requirements.jsonl)：每个必要需求独立记录正确接口、参数、字段、主体标签、期望固定值、初始化期望/允许扩展。未验证等价替代时，替代接口数组为空。本轮新增独立评估器，原 Answer Eval 一条断言未变。对实际成功的审计调用与 Evidence ID 关联，解析保存的 source_raw_json envelope，要求正确 source_interface、行标签、字段和值匹配，不能用仅名字或正文同数字代替。失败/超时保留分母。

运行时召回同时统计原始官方结果发现、注册成功、全缺口闭合；对未新增固定测试所需接口的调用记为 ineffective（不等于所有真实业务场景下不必要；另统计对已激活精确接口重复且未新增）。不把未知的历史实际字段核验值补成通过。

## S18/S19 真实小样（改造后）

- **S18**: done，7 候选，3740 Token / 3.382s，选择 ['stock_sy_jz_em', 'stock_yysj_em', 'stock_zcfz_em']，实际注册 ['stock_sy_jz_em', 'stock_yysj_em', 'stock_zcfz_em']。核验字段/主体/值及正文有效引用：[('stock_zcfz_em', True, True), ('stock_sy_jz_em', True, True), ('stock_yysj_em', True, True)]。 [真实 Trace JSON](selector-eval/coverage-smoke-S18-trace.json) · [真实 Trace UI](selector-eval/coverage-smoke-S18-trace.png)。

- **S19**: done，20 候选，9977 Token / 2.777s，选择 ['stock_jgdy_tj_em', 'stock_sy_jz_em', 'stock_lrb_em']，实际注册 ['stock_jgdy_tj_em', 'stock_sy_jz_em', 'stock_lrb_em']。核验字段/主体/值及正文有效引用：[('stock_lrb_em', True, True), ('stock_sy_jz_em', True, True), ('stock_jgdy_tj_em', True, True)]。 [真实 Trace JSON](selector-eval/coverage-smoke-S19-trace.json) · [真实 Trace UI](selector-eval/coverage-smoke-S19-trace.png)。

两条新真实 Trace ID 分别为 089c47f518ddeba39ec8e1b59714820f、0dc29e83b04eca86da9db83c90739cbd；均13 Span、成功。独立字段评估 6/6，初始候选/精排/注册各6/6，无需 runtime 发现。

## 正式30题真实 C2 回归（旧 A/B/C 不重跑、不覆盖）

真实 DeepSeek/TypeSafe 原 URL/KEY，AgentScope、固定数据 MCP、严格 Answer Eval 同基线；正式 C2 采用 jobs=2，旧 A/B/C jobs不同且并发交叠，耗时是观测结果非单独压力实验；不修改历史评分和 Gold。预检与S18/S19额外小样不计入正式30题。

| 指标 | 旧 A | 旧 B | 旧 C | 新 C2 |
|---|---:|---:|---:|---:|
| 完成 | 29/30 | 27/30 | 29/30 | 30/30 |
| 严格通过 | 24/30 | 19/30 | 26/30 | 28/30 |
| Evidence 完整 | 57/60 (95.0%) | 41/60 (68.3%) | 57/60 (95.0%) | 60/60 (100.0%) |
| Top20 召回 | — | 48/60 (80.0%) | 48/60 (80.0%) | 60/60 (100.0%) |
| Jev 精排召回 | — | 47/60 (78.3%) | 47/60 (78.3%) | 52/60 (86.7%) |
| 初始注册覆盖 | 44/60 (73.3%) | 48/60 (80.0%) | 48/60 (80.0%) | 60/60 (100.0%) |
| 模型首轮可见覆盖 | 44/60 (73.3%) | 48/60 (80.0%) | 48/60 (80.0%) | 60/60 (100.0%) |
| 运行时补齐首轮缺口 | 15/16 (93.8%) | 0/12 (0.0%) | 10/12 (83.3%) | 0/0 (N/A) |
| 初始注册均数/最大 | 6/6 | 1.97/5 | 1.97/5 | 2.17/5 |
| 重复注册 | 0/240 | 0/59 | 0/116 | 0/73 |
| 发现调用次数 | 15 | 0 | 15 | 14 |
| 候选数平均 | — | 20.00 (n=30) | 20.00 (n=30) | 7.40 (n=30) |
| 初始搜索平均ms | 454.36 (n=30) | 375.71 (n=30) | 378.42 (n=30) | 201.43 (n=30) |
| Selector 平均 Token | 0.00 (n=29) | 10082.69 (n=29) | 10071.76 (n=29) | 3863.38 (n=26) |
| Selector <=8K (已知Usage) | — | 0/29 | 0/29 | 23/26 |
| Selector P50/P95秒 | — | 2.43/3.81 | 2.32/4.12 | 2.19/5.04 |
| 主模型平均 Token | 29437.38 (n=29) | 21172.33 (n=27) | 29000.10 (n=29) | 36478.13 (n=30) |
| 总Token平均（实际Usage） | 29437.38 (n=29) | 31523.27 (n=26) | 39678.32 (n=28) | 38083.65 (n=26) |
| 首次实际数据平均秒 | 5.23 (n=30) | 7.69 (n=29) | 9.63 (n=30) | 7.83 (n=30) |
| 端到端P50/P95秒 | 12.23/56.45 | 15.62/120.05 | 18.86/96.94 | 14.43/95.91 |

真实 Usage 缺失不补0；超时/降级保持分母。各组降级与执行错误：{'A': {'fallback': {}, 'errors': {'TimeoutError': 1}}, 'B': {'fallback': {'timeout': 1}, 'errors': {'TimeoutError': 3}}, 'C': {'fallback': {'timeout': 1}, 'errors': {'TimeoutError': 1}}, 'C2': {'fallback': {'timeout': 4}, 'errors': {}}}

分场景严格通过：{'A': {'single': [7, 10], 'company': [9, 10], 'comparison': [4, 5], 'complex': [4, 5]}, 'B': {'single': [10, 10], 'company': [4, 10], 'comparison': [5, 5], 'complex': [0, 5]}, 'C': {'single': [8, 10], 'company': [8, 10], 'comparison': [5, 5], 'complex': [5, 5]}, 'C2': {'single': [10, 10], 'company': [9, 10], 'comparison': [4, 5], 'complex': [5, 5]}}

同题均完成且具有真实总Usage：
- 相对旧A，26道，均值 31074.04 → 38083.65 Token，变化 22.6%。并非货币费用（不同模型费率）。
- 相对旧C，24道，均值 36583.92 → 31388.71 Token，变化 -14.2%。并非货币费用（不同模型费率）。

### 独立 Tool Discovery Eval

| 指标 | C2 实测 (分子/分母) |
|---|---:|
| initial_coverage | 60/60 (100.0%) |
| top20_recall | 60/60 (100.0%) |
| jev_recall | 52/60 (86.7%) |
| runtime_found_all_gaps | 0/0 (N/A：未出现该条件) |
| runtime_targeted_recall | 0/0 (N/A：未出现该条件) |
| initial_selected_registration | 52/52 (100.0%) |
| runtime_registered_all_gaps | 0/0 (N/A：未出现该条件) |
| runtime_registration_success | 0/0 (N/A：未出现该条件) |
| data_satisfaction | 60/60 (100.0%) |
| repeat_active_exact | 0/14 (0.0%) |
| ineffective_discovery | 14/14 (100.0%) |
| confirmed_unnecessary | 12/14 (85.7%) |

注意运行时缺口必须有真实分母。0/0 不宣称100%；ineffective_discovery 以固定任务所需新接口未闭合来衡量效率，包含合理但没有结果的尝试；confirmed_unnecessary 仅在此前已实际取得全部固定需求证据（通过 audit/timeline 对齐）后还发起发现时记录；两个指标不应混淆。

逐题结果（严格标准未变）：
| Case | 旧C | C2 | 字段实际满足 | C2 Jev Token | C2 status |
|---|---|---|---|---:|---|
| S01 | fail | pass | 1/1 | 959 | done |
| S02 | pass | pass | 1/1 | 865 | done |
| S03 | pass | pass | 1/1 | 5641 | done |
| S04 | pass | pass | 1/1 | 757 | done |
| S05 | pass | pass | 1/1 | 763 | done |
| S06 | pass | pass | 1/1 | 859 | done |
| S07 | fail | pass | 1/1 | unavailable | done |
| S08 | pass | pass | 1/1 | 793 | done |
| S09 | pass | pass | 1/1 | 828 | done |
| S10 | pass | pass | 1/1 | 3098 | done |
| S11 | pass | pass | 2/2 | 1563 | done |
| S12 | pass | pass | 2/2 | 5752 | done |
| S13 | pass | fail | 2/2 | 8019 | done |
| S14 | pass | pass | 2/2 | 3796 | done |
| S15 | pass | pass | 2/2 | 1432 | done |
| S16 | pass | pass | 2/2 | 8526 | done |
| S17 | pass | pass | 3/3 | 5829 | done |
| S18 | fail | pass | 3/3 | 3740 | done |
| S19 | fail | pass | 3/3 | unavailable | done |
| S20 | pass | pass | 4/4 | 9148 | done |
| S21 | pass | fail | 2/2 | unavailable | done |
| S22 | pass | pass | 2/2 | unavailable | done |
| S23 | pass | pass | 2/2 | 3594 | done |
| S24 | pass | pass | 2/2 | 3466 | done |
| S25 | pass | pass | 2/2 | 3323 | done |
| S26 | pass | pass | 3/3 | 5188 | done |
| S27 | pass | pass | 3/3 | 7419 | done |
| S28 | pass | pass | 3/3 | 5249 | done |
| S29 | pass | pass | 3/3 | 4221 | done |
| S30 | pass | pass | 3/3 | 5620 | done |

[真实30题原始记录（含实际运行时搜索词和官方结果）](selector-eval/coverage-C.jsonl) · [独立需求评估（每需求）](selector-eval/coverage-discovery-eval.json) · [完整统计](selector-eval/coverage-summary.json)

## 验收目标与结论（正式 C2 30/30）

| 门槛 | 实际 | 判定 |
|---|---|---|
| 严格答案 ≥26/30 | 28/30；S13/S21严格未过 | 通过 |
| Evidence ≥95% | 60/60；返回原始字段/值/指定参数与标签独立核验60/60 | 通过（固定数据契约） |
| 必要补充召回100% | 正式30题初始化60/60，自然缺口0/0；独立强制缺口4/4并全部满足实际字段 | 正常路径通过；正式组 N/A，不作100%断言 |
| Top20 召回≥95% | 60/60，相比旧48/60 | 通过 |
| Selector Token≤8K | 已知26次均值3863、P95 8526，23/26逐次≤8K；4次超时Usage不可用 | 均值通过，逐次并非全部达标 |
| Selector P50≤2.5秒 | 2.194秒（全30，包含超时） | 通过 |
| 无效发现≤5% | 已实际满足全部需求后仍发现12/14（85.7%）；固定缺口闭合无效14/14 | 未通过 |

初始候选均数20→7.4；实际注册1.97→2.17，最大仍5。正确工具候选60/60、Jev直接精排52/60（4个超时的8项需求未产生评分，成功精排26次对应52/52）；4次在约5秒总时限降级，原始官方分池候选顺序仍使60/60成功注册。Jev新的P50 2.19s，小于2.5s，P95 5.04s含超时；已知Token均值较旧10072下降61.6%。24个新旧C同题均完成且有真实总Usage，C2平均31389 vs旧36584，下降14.2%；26个新C2和原A同题总Token仍高22.6%。主模型均值36478（含多轮重复尝试），不能声称端到端已节省于原A，也不能估算不同模型实际费用。

正式 S18 全3项成功引用；S19 Jev 超时后官方分池降级仍注册3项所需接口，三项实际字段及引用正确。正式 S18 Trace ID 0d19d4bf13a0c4b96b90dd83b0b833f4（26 Span，[完整链路](selector-eval/coverage-formal-S18-trace.json)），正式 S19 ID 865b07954170f4b2ad33e000c27e9211（13 Span，[完整链路](selector-eval/coverage-formal-S19-trace.json)）；之前成功的 S18/S19 真实精排小样分别保留；不要把降级冒充 Jev 成功。正式30题初始全覆盖，故无法从这组计算100%运行时缺口召回；另做下一节受控验收。

### 两条真实强制缺口实验（单独，不计入正式30）

仅评估运行器将初始 TopK 暂设为1，保留真实 DeepSeek/Jev/ReAct/真实 MCP 和相同 Gold；生产配置上限仍5。S18 初始预约披露工具，运行时明确搜索“东方财富 沪深A股 资产负债表 stock_zcfz_em 2024年一季度 货币资金”及“东方财富 个股商誉减值明细 2025年底 商誉金额”，正确两个均注册并返回所需字段。S19 初始利润表，运行时一次搜索“东方财富 个股商誉减值明细 2025年12月31日 商誉, 东方财富 机构调研统计 接待机构数量 2026年11月”，两个缺口均正确补齐。三次发现全部闭合真实缺口，4/4 找到、4/4 注册、6/6 真实原始数据字段满足；S18 回答引用未全部与数值同段，因此严格答案未通过（字段满足不冒充答案通过），S19 严格通过。

[强制缺口原始运行](selector-eval/coverage-forced-gap.jsonl) · [独立评估](selector-eval/coverage-forced-gap-eval.json) · [S18完整Trace](selector-eval/coverage-forced-S18-trace.json) · [S19完整Trace](selector-eval/coverage-forced-S19-trace.json)。

### 两个严格答案失败与运行时残留问题

- S13：两个必要接口都正确、证据及原始字段均满足；商誉114.22的引用被放在分号后下一分句，原严格 citation/value 同段规则不通过。没有降低标准。
- S21：两只股票确实按固定测试目标参数取到收盘值、证据 ID 齐全，但原固定测试行的日期/代码及其他字段均 null，数值是合成测试值；真实模型因量级/行日期缺失不采信，没有在对应事实后引用。严格失败保留。字段满足率定义针对固定契约（此题 Gold labels 为空，用实际接口参数约束日期/主体）；不能宣称行内日期本身已核实，更不能当真实市场数据。
- 14 次正式运行时发现都不补初始接口缺口；12 次已经实际获取全部固定需求后仍发出发现。还有2次无法确认当时已满足全部数据，不能一概称为盲搜。重复精确接口、未新增的指标为0/14，但模型仍会为量级、日期字段的顾虑或多余查证发起额外发现，S01甚至出现反复查询，正式主模型Token尾部较高。工具层已阻止多次明显重复注册，并区分缺口查询，但不能把减少注册等同于减少调用。下一步应针对模型在已取得可核对的工具数据后、仍盲目重搜/遗漏引用的具体轨迹，设计更可靠的结果核对与必要性判断；不靠全局禁用discover、硬锁Agent Loop或放宽评估。
- 4次 Jev 超时分别 S07/S19/S21/S22；不重跑覆盖真实结果。程序降级正常，4次真正消耗的Selector Token未知。正式预检1次865 Token（1.392s）、两题小样预检865 Token（3.000s）、强制缺口预检865 Token（1.612s）及对应运行各自是单独验证成本，未混入正式30均值。

结论：这轮已修复原始候选覆盖缺口、S18/S19真实专项，显著降低Selector成本并提高严格答题率；仍未达到无效发现门槛，补充召回100%仅在受控缺口的独立样本中成立，不视为通用保证。保留 Draft 且默认关闭，暂不自动合并或部署。

## 最终回归和文件清单

- 专项首次31项通过；最终 Windows + 隔离 PostgreSQL 16.10 完整回归 **1187 passed, 1 warning in 156.50s**，独立测试PG/MCP/Viewer均停止；前端4项全部通过及 TypeScript/Vite build 通过，实测 UI 截图已核验。生产数据及服务未触碰。
- 真实配置值对待公开的全部新增源码和固定合成测试工件进行凭证匹配扫描，无新增真实密钥。原90条A/B/C结果与报告保持原样。无 Catalog、AKShare官方搜索、金融中台、Tool核心注册、Agent Loop、EvidenceCollector、Claim Checker、数据库修改；同一PR Draft，不合并、不部署。

- `agent_eval/cases/dynamic_akshare/tool_discovery_requirements.jsonl`
- `agent_eval/dynamic_tools/selector_eval.py`
- `agent_eval/dynamic_tools/tool_discovery_eval.py`
- `docs/selector-coverage-repair.md`
- `docs/selector-eval/coverage-C.jsonl`
- `docs/selector-eval/coverage-before-S18.json`
- `docs/selector-eval/coverage-before-S19.json`
- `docs/selector-eval/coverage-discovery-eval.json`
- `docs/selector-eval/coverage-forced-S18-trace.json`
- `docs/selector-eval/coverage-forced-S19-trace.json`
- `docs/selector-eval/coverage-forced-gap-eval.json`
- `docs/selector-eval/coverage-forced-gap.jsonl`
- `docs/selector-eval/coverage-formal-S18-trace.json`
- `docs/selector-eval/coverage-formal-S19-trace.json`
- `docs/selector-eval/coverage-smoke-S18-trace.json`
- `docs/selector-eval/coverage-smoke-S18-trace.png`
- `docs/selector-eval/coverage-smoke-S19-trace.json`
- `docs/selector-eval/coverage-smoke-S19-trace.png`
- `docs/selector-eval/coverage-smoke-discovery-eval.json`
- `docs/selector-eval/coverage-smoke.jsonl`
- `docs/selector-eval/coverage-summary.json`
- `services/agent-service/agent_service/agents/context.py`
- `services/agent-service/agent_service/agents/otel_tracing.py`
- `services/agent-service/agent_service/tools/akshare/coverage.py`
- `services/agent-service/agent_service/tools/akshare/selector.py`
- `services/agent-service/agent_service/tools/akshare/toolkit.py`
- `tests/test_financial_tool_selector.py`
- `tests/test_tool_discovery_coverage.py`
- `tools/trace-viewer/backend/app/parser.py`
