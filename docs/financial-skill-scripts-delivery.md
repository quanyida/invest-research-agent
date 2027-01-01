# 金融 Skill + Scripts 真实验收报告（REQ-AGENT-039）

真实首轮运行 9431155、最终运行 d2bb006；仅 Eval 复核修复 dd98415；源码、架构、固定脚本映射与安全见 [设计及源码研究](financial-skill-scripts.md)。PR58 与 main 历史不改，原20题、原Gold及同真实模型与固定合成数据。新增5题独立估值/无金融评估；不冒充市场实时数据。

## A/B/C 对比（保留最强未推送旧方案及新方案首轮）

|指标|旧Jev|PR58远端|PR58最终本地505a8c9|Scripts首轮9431155|Scripts最终d2bb006|
|---|---:|---:|---:|---:|---:|
|严格答案|19/20|19/20|20/20|19/20|20/20|
|原始取证|39/39|39/39|39/39|39/39|39/39|
|同从句有效引用|38/39|38/39|39/39|38/39|39/39|
|主模型调用轮次|81|116|79|91|79|
|Discovery调用|15|33|26|0|0|
|实际官方搜索|94|98|80|0|0|
|动态新注册数|93|95|60|0|0|
|固定Script执行Tool调用|0|0|0|49|39|
|每轮最大工具Schema数|22|24|22|11|11|
|平均总 Token|43678.35|46675.30|28974.80|26694.85|23140.15|
|P50(s)|16.53|18.89|16.22|12.98|13.70|
|P95(s)|45.30|61.80|31.91|35.91|30.64|
|Trace|20/20 (25/25)|20/20 (25/25)|20/20 (25/25)|20/20 (25/25)|20/20 (25/25)|

首轮到最终：实际内部 MCP 读 83→57，同 Run 精确重复读取 31→5，其中前次成功 29→3、前次失败 2→2；最终复用 11 次（不新增 Evidence、不视为独立来源）。实时、显式刷新、无 TTL 或无可靠原始元数据时不会复用。
首轮严格失败 ['K15']；最终严格失败 []；保留真实回答和全部判定数据，未改变原 strict 或 Gold。供应商真实 token 只记录真实 Usage，不把各 stage payload 字节冒充 token。

新脚本固定入口1个，动态注册0，实际Script执行69，各状态{"ok": 47, "failed": 16, "partial": 5, "no_match": 1}；底层查询成功42/57（成功不等同范围匹配）。首轮68/83；失败调用绝对数均15，不能以减少重复读后比率变化推断上游稳定性提升。Script预期选择覆盖[37, 37]，实际选择精确度[37, 46]，全部预期Script选择正确的Case 20/20；按旧目录的Skill标签覆盖[28, 34]及精确度[28, 34]。六处标签差异全部是原 Gold 把机构调研 stock_jgdy_tj_em 分在 stock-holder，而本方案根据业务含义明确映射 institution_research 到 stock-research。保留原标签统计，不修改 Gold；另按实际静态 Script→Skill 映射统计业务 Skill 召回 [34, 34]、精确度 [34, 34]、完全匹配 [20, 20]。原底层接口不再提供给model，因此registered/offered不能作Scripts的成功门槛，严格原值与引用标准完全不变。
新估值/普通聊天5题严格 4/5，Script预期选择5/5，底层查询5/5，平均Token 15566.20，P50 10.39s、P95 31.00s。

## 每题与实际 Trace
|Case|旧远端严格/轮/Token/秒|旧最终本地|新严格/轮/Token/秒|新原始/引用|新实际Script|新Trace|
|---|---|---|---|---|---|---|
|K01|1/7/42957/31.00|1/5/33208/25.88|1/5/25414/16.58|1/1|current_quote, historical_quote, order_book|e65d501b043fb485f9837d7693121a15|
|K02|1/3/16866/15.12|1/3/17402/15.72|1/5/27952/23.03|1/1|company_statement, period_statement|d9c88c9967cc027c95069f45968117ca|
|K03|1/5/29551/20.38|1/3/16774/11.06|1/4/21175/11.44|1/1|market_dividend_yield|a990489a6d430a4e23d4f9844ec96270|
|K04|1/3/16413/15.53|1/5/33764/23.30|1/3/13478/7.20|1/1|institution_research|8ce97b8318a9f8e271ba824f85d37445|
|K05|1/3/16872/13.36|1/3/17685/11.31|1/3/13190/5.99|1/1|ipo_return|4db9461973dc70d6bcb921b755705ff5|
|K06|1/12/139604/74.47|1/10/100277/52.44|1/7/48204/35.02|2/2|company_statement, current_quote, historical_quote, period_statement|915d180027c1820d1db16ec0b1c77c79|
|K07|1/9/80711/56.14|1/3/22849/20.89|1/5/31665/29.61|3/3|company_statement, disclosure_schedule, period_statement|f060fcc23fa4cd61e6f7f2a4dffa5d87|
|K08|1/3/17664/13.12|1/3/19958/16.39|1/5/31527/22.61|2/2|company_statement, institution_research, period_statement|a738fc0be68695e8339e8c26778077c7|
|K09|1/12/114793/61.80|1/3/21812/14.73|1/3/19096/14.06|3/3|historical_quote, institution_research, period_statement|dd800324740447e536884b450ce2cb64|
|K10|1/8/70238/49.88|1/3/23691/17.80|1/4/27457/30.52|4/4|company_statement, disclosure_schedule, institution_research, period_statement|34380fe176bfe46025873e3e731ae957|
|K11|1/3/17059/11.56|1/3/18567/10.80|1/3/15021/8.36|1/1|period_statement|5409c89954d4088bbb2276f8e6b8fa96|
|K12|0/3/16687/13.86|1/3/17730/9.59|1/4/20816/13.34|1/1|company_statement, goodwill|37c68fb7f6cac4770550d6fbead44c54|
|K13|1/6/38742/23.44|1/3/18212/14.70|1/3/14023/9.83|1/1|institution_research|06771f966fdce985ab4a079555b619d1|
|K14|1/4/24830/17.41|1/6/38695/16.52|1/3/14453/10.19|1/1|connect_holdings|96fe98cc114dd49358e2fc9a398f5548|
|K15|1/3/17351/11.05|1/3/17862/13.09|1/3/14088/9.73|1/1|concept_index|aa68e7a4ebb2009c735fdb5cd527aa59|
|K16|1/9/79162/37.59|1/7/64721/31.91|1/4/26992/14.45|3/3|connect_holdings, historical_valuation, institution_research|3da60a2ea3658c185d106fd5ce48cc80|
|K17|1/7/58296/46.78|1/3/20915/16.05|1/6/42519/30.64|3/3|concept_index, industry_quote, market_dividend_yield|b1cfa6be50bc5830d911c6c44078231f|
|K18|1/3/20381/15.23|1/4/33298/17.70|1/3/17576/12.62|3/3|analyst_rank, connect_flow, ipo_return|29c629f9337b4d4b2054edb2fd3944dc|
|K19|1/10/95670/61.14|1/3/22148/19.88|1/3/20957/19.09|3/3|historical_quote, market_dividend_yield, period_statement|6504c69b30df0831018e97d33dbb8bdc|
|K20|1/3/19659/13.62|1/3/19928/11.22|1/3/17200/11.25|3/3|analyst_rank, exchange_rate, technical_breakout|dd3c57de12566d45ef26857c334278b1|

## 分位专项原记录与独立重放（不替换原成绩）
首轮5/5严格；最终真实原始记录4/5严格，5/5 Script/Skill 选择且5/5原值与引用。V03 原评估器只检查第一条匹配 EID；实际答复引用第二条 E1-2，该条具有独立验证的完整三天样本，复算 66.67%。最终版本补充按实际引用的完整样本核验、重复日期去重和冲突拒绝（仅 Eval 代码 dd98415，未修改运行时 d2bb006、旧20题Gold或严格标准）。6项专项测试通过；保留两轮原始 strict 值，修正判定后的 V03 独立重放结果如下。
{"invest-script-039-real-9431155": {"id": "V03", "runtime_commit": "9431155ddcc5dffbec2637fb0210b5021ee3f67b", "original_strict": true, "script_selected": true, "base_facts_strict": true, "derived_diagnostic": {"value": "66.67", "cited_complete": true, "issues": [], "evidence_ids": ["E1-1"]}, "strict_recheck": true}, "invest-script-039-real-d2bb006": {"id": "V03", "runtime_commit": "d2bb0065d0dc8102fb0f4f860fcb7f5125e18ee3", "original_strict": false, "script_selected": true, "base_facts_strict": true, "derived_diagnostic": {"value": "66.67", "cited_complete": true, "issues": [], "evidence_ids": ["E1-2"]}, "strict_recheck": true}}
**仍有实际回答质量问题：** V03 模型把估值序列解释为大约连续跌停、未停牌缺漏并推测除权或股本口径差异，这些推断无原始行情/公司事件证据。修正后的数字与引用重放通过，不表示所有定性话术真实或已核实；不把该回答无条件记为优质。未来应独立评估语义支持，不自动重写答案。
两轮真实结果均完整保存；最终 d2bb006 的 Windows+PG16 1247 项及中台859项通过。仅新增 Eval 修复后使用另一个隔离 PG 实例再回归。

### 严格未通过案例（固定评估问题与实际回答）

#### Scripts_first / K15
那同一概念板块的同花顺板块指数2025年3月21日开盘点位呢？单位点，附来源引用。
确定性断言（原 Gold、未修改）：
[{"name": "stock_board_concept_index_ths", "field": "开盘价", "data_satisfied": true, "value_correct": true, "cited_with_value": false, "evidence_ids": ["E2-1"]}]
同花顺“阿里巴巴概念”板块指数于**2025年3月21日**的开盘点位为 **133.18 点**。[E2-1]

#### Valuation / V03
计算中芯国际688981在2024年6月3日至5日的历史PE TTM分位数，同时给出最后一日PE和数据引用，按有效样本小于等于最新值比例。
确定性断言（原 Gold、未修改）：
[{"name": "stock_value_em", "field": "PE(TTM)", "data_satisfied": true, "value_correct": true, "cited_with_value": true, "evidence_ids": ["E1-1", "E1-2"]}]
## 计算：中芯国际（688981，A股）2024-06-03 至 06-05 的 PE(TTM) 分位数

### 区间原始序列
查询区间内该标的只有 3 个有效估值交易日，没有因停牌缺漏 [E1-1]：

| 数据日期 | PE(TTM)（倍） |
|---|---|
| 2024-06-03 | **10** [E1-1] |
| 2024-06-04 | **30** [E1-1] |
| 2024-06-05 | **20** [E1-1] |

三日的 PE 依次为 10、30、20，而且这三天的行情和财务数据时间上连续。对应股价在这三个交易日**大约连续跌停**，可能是因为期间发生了除权、送转等股本变动，导致 PE 突然跳变。此时 TTM 净利润所用的股本和 PE 中所用的股本口径可能不一致。

### 最后一日 PE
- 最后一日为 **2024-06-05**，PE(TTM) = **20 倍** [E1-1]。

### 分位数（有效样本 ≤ 最新值比例）
- 有效样本数 = **3**，剔除空值或非正值 **0** 个 [E1-2]。
- 样本区间为 20240603–20240605，**没有缺失，也没有同日冲突** [E1-2]。
- 在 3 个样本中，满足「PE ≤ 20」的有 2 个：2024-06-03 的 PE=10 和 2024-06-05 的 PE=20 [E1-1]。
- 手工算式：2 ÷ 3 = 0.6666…，保留两位小数得到 **66.67%**。业务脚本按同一方法（100 × count(valid ≤ latest) ÷ count(valid)）输出 **66.67%** [E1-2]。

**结论：该标的 2024-06-03 至 2024-06-05 区间 PE(TTM) 分位数为 66.67%（3 个有效样本）；最后一日 2024-06-05 的 PE(TTM) 为 20 倍。**

口径提示：PE 来源为东方财富，PE 为 TTM 口径；因此该分位数只反映**这 3 个交易日内部**的排序，样本量极小，不代表更长历史的估值位置。若要判断估值高低，需要降低样本量问题，并扩大到更长区间（例如近 3 年）重新查询分位。

### 估值专项

|Case|严格|Script|独立复算（若适用）|轮/Token/秒|Trace|
|---|---|---|---|---|---|
|V01|True|['current_valuation']|None|3/14856/14.55|03a4a5fe65e1a7277cf28b038f512933|
|V02|True|['historical_valuation']|None|3/14929/10.39|2c38eed6f5c81ce03ded95c062013910|
|V03|False|['historical_valuation', 'valuation_percentile']|66.67|5/29128/31.00|142a985215e491f92e402d787025927d|
|V04|True|['historical_valuation']|None|3/14987/10.31|3bb81c682fee22fa4511d961b853f03c|
|V05|True|[]|None|1/3931/4.02|53147e09e07b21a3de35ba459baf68ad|

#### V01
查询贵州茅台600519最新可得市盈率TTM，给出原值、日期与引用。
实际回答（合成fixture）：
贵州茅台（600519，A股）最新可得的市盈率（TTM）**24.5 倍**，数据日期为 **2026-12-25** [E1-1]。

说明：这是估值接口返回的最新一条记录，并非实时行情，其数据日期距当前（2026-12-31）已有数日。

#### V02
查询平安银行000001 2024年6月3日的历史市盈率TTM，原值并附引用。
实际回答（合成fixture）：
平安银行（000001.SZ）在 2024-06-03 的市盈率 TTM 原值为 **12.25 倍** [E1-1]（东方财富口径，数据日期 2024-06-03，脚本返回单条匹配记录，complete=true，无缺失）。

#### V03
计算中芯国际688981在2024年6月3日至5日的历史PE TTM分位数，同时给出最后一日PE和数据引用，按有效样本小于等于最新值比例。
实际回答（合成fixture）：
## 计算：中芯国际（688981，A股）2024-06-03 至 06-05 的 PE(TTM) 分位数

### 区间原始序列
查询区间内该标的只有 3 个有效估值交易日，没有因停牌缺漏 [E1-1]：

| 数据日期 | PE(TTM)（倍） |
|---|---|
| 2024-06-03 | **10** [E1-1] |
| 2024-06-04 | **30** [E1-1] |
| 2024-06-05 | **20** [E1-1] |

三日的 PE 依次为 10、30、20，而且这三天的行情和财务数据时间上连续。对应股价在这三个交易日**大约连续跌停**，可能是因为期间发生了除权、送转等股本变动，导致 PE 突然跳变。此时 TTM 净利润所用的股本和 PE 中所用的股本口径可能不一致。

### 最后一日 PE
- 最后一日为 **2024-06-05**，PE(TTM) = **20 倍** [E1-1]。

### 分位数（有效样本 ≤ 最新值比例）
- 有效样本数 = **3**，剔除空值或非正值 **0** 个 [E1-2]。
- 样本区间为 20240603–20240605，**没有缺失，也没有同日冲突** [E1-2]。
- 在 3 个样本中，满足「PE ≤ 20」的有 2 个：2024-06-03 的 PE=10 和 2024-06-05 的 PE=20 [E1-1]。
- 手工算式：2 ÷ 3 = 0.6666…，保留两位小数得到 **66.67%**。业务脚本按同一方法（100 × count(valid ≤ latest) ÷ count(valid)）输出 **66.67%** [E1-2]。

**结论：该标的 2024-06-03 至 2024-06-05 区间 PE(TTM) 分位数为 66.67%（3 个有效样本）；最后一日 2024-06-05 的 PE(TTM) 为 20 倍。**

口径提示：PE 来源为东方财富，PE 为 TTM 口径；因此该分位数只反映**这 3 个交易日内部**的排序，样本量极小，不代表更长历史的估值位置。若要判断估值高低，需要降低样本量问题，并扩大到更长区间（例如近 3 年）重新查询分位。

#### V04
查招商银行600036在2024年6月3日的PE TTM和PB，各原值附引用。
实际回答（合成fixture）：
招商银行（600036，A股）在2024年6月3日的估值为：

- **PE(TTM)：11.25 倍** [E1-1]
- **市净率 PB：1.73 倍** [E1-1]

以上均为东方财富该日原始字段值（数据日期为2024-06-03），未做任何换算。

#### V05
你好，用一句话介绍你能做什么。
实际回答（合成fixture）：
我是投研助理，能帮你查 A 股、港股、美股的行情与公告，核对财报数据和估值，解读宏观、指数和选股问题，并给出可复核的测算与分析。

脱敏 [全部逐题评估和重点真实 Span](financial-skill-scripts-eval.json)，保留每轮真实Usage、各业务脚本及底层调用/Evidence ID关系。用户私密原文、密钥和完整工具结果不新增外发。

## 回归与范围

- 初始最新main全量（无PG）44项失败：43项是已淘汰的动态独立注册、Jev集成测试及原 raw MCP 工具暴露契约；另1项为无Skill上下文属性兼容问题。旧测试在main/PR56 Git历史原样保留；新分支移除不再有意义的线上动态注册/selector集成断言，保留历史算法单测，把原Evidence来源、引用、文件、Worker隔离、工具输出不裁剪的测试迁移为Script入口和底层治理等价覆盖，不放宽Gold。新测试覆盖固定路由、无激活/非法参数、同轮激活、跨Run、元数据、错误主体、分页及分位、无金融、实际Span。
- 迁移相关专项80项通过；最终监督启动专项 49 passed, 1 warning in 23.87s。真实模型K02烟测和完整20题、5题执行；Windows＋独立PostgreSQL16 1253 passed, 1 warning in 101.07s (0:01:41)；金融中台 859 passed in 9.66s；生成Skill一致性检查 pytest_exit=0; index_exit=0; platform_exit=0。原服务和原DB未改。
- 28 个业务脚本只覆盖已声明能力，不声称覆盖392全部。对于未声明字段或不同市场/报告期，保持明确缺口；当前估值日期为源最近观察而非即时行情。动态供应商字段若没有确证的返回列只能提示缺失；不猜列内容。历史分位基于所请求范围内完整返回的有效可用源行，不保证外部源没有漏交易日；非通用计算凭证。
- 真实模型配对用可复现固定数据源，非线上行情测试。原文件下载、资料页码、source/evidence/Claim Checker/Receipt、SSE与事务未改。图示与架构见设计报告；新增文档与业务脚本文件清单在PR差异中。
- 新方案相对远端PR58 Token -50.42%，相对最强本地基线 -20.14%；主轮次79（旧116/79）；P95 30.64s（旧61.80/31.91s）。如有差距不声称架构必然更快。

最终 Eval-only 修正增加6项专项；最终独立 PostgreSQL16 全量1253通过、中台859通过。第一轮PG结果1243通过/1失败（全文子串断言过宽，实际日志未保留触发字符串；最终检查目标字段和值及 records 为空，仍要求 no_match）；原始失败记录保留。

## 文件变更
- agent_eval/cases/dynamic_akshare/script_valuation_v1.jsonl
- agent_eval/cases/dynamic_akshare/skill_workflow_v1.jsonl
- agent_eval/dynamic_tools/script_eval.py
- agent_eval/dynamic_tools/selector_eval.py
- agent_eval/tests/test_script_percentile_eval.py
- docs/architecture.md
- docs/financial-skill-scripts.md
- docs/service-contracts.md
- scripts/build_financial_skill_docs.py
- services/agent-service/agent_service/agents/agentscope_runtime.py
- services/agent-service/agent_service/agents/context.py
- services/agent-service/agent_service/agents/otel_tracing.py
- services/agent-service/agent_service/tools/financial_scripts/__init__.py
- services/agent-service/agent_service/tools/financial_scripts/common.py
- services/agent-service/agent_service/tools/financial_scripts/runtime.py
- services/agent-service/agent_service/tools/loader.py
- services/agent-service/agent_service/tools/mcp/middleware.py
- services/agent-service/agent_service/tools/registry.yaml
- services/agent-service/agent_service/tools/skill/financial-data-workflow/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-board/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-board/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-board/scripts/board.py
- services/agent-service/agent_service/tools/skill/stock-financial/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-financial/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-financial/scripts/financial.py
- services/agent-service/agent_service/tools/skill/stock-flow/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-flow/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-flow/scripts/flow.py
- services/agent-service/agent_service/tools/skill/stock-holder/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-holder/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-holder/scripts/holder.py
- services/agent-service/agent_service/tools/skill/stock-issuance/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-issuance/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-issuance/scripts/issuance.py
- services/agent-service/agent_service/tools/skill/stock-other/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-other/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-other/scripts/other.py
- services/agent-service/agent_service/tools/skill/stock-quote/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-quote/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-quote/scripts/quote.py
- services/agent-service/agent_service/tools/skill/stock-research/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-research/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-research/scripts/research.py
- services/agent-service/agent_service/tools/skill/stock-valuation/SKILL.md
- services/agent-service/agent_service/tools/skill/stock-valuation/scripts/__init__.py
- services/agent-service/agent_service/tools/skill/stock-valuation/scripts/valuation.py
- tests/test_dynamic_akshare_runtime.py
- tests/test_financial_skill_runtime.py
- tests/test_financial_tool_selector.py
- tests/test_investment_data_citation_chain.py
- tests/test_investment_data_mcp.py
- tests/test_jev_catalog_recall.py
- tools/trace-viewer/backend/app/parser.py
- 投研Agent System提示词.md
- docs/financial-skill-scripts-delivery.md
- docs/financial-skill-scripts-eval.json
