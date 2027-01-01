# 金融业务 Skill + Scripts（REQ-AGENT-039）

> 本文记录 PR59 原实现和原验收基线，不覆盖历史结论。REQ-AGENT-040 已将供应商转换逻辑迁入 [中台业务 API](../services/investment-data-platform/docs/api-reference.md)，当前运行契约见新文档。

## 基线和实际源码审查
2026-12-31 获取 origin/main：a4ebb8dacc9b9a75d852ed2da76fcc50129f8d32（PR #56）；PR #58 远端 e4f63c8，未合并、未修改。独立本地候选505a8c9全量评估作为额外严格基线，不合并旧分支。

- AgentScope 2.0.12 实查：SkillViewer.call(skill, _agent_state) 只调用 get_skills_method 并返回 target_skill.markdown；input_schema无脚本参数。Toolkit.__init__ 直接构造RegisteredTool(SkillViewer)，未提供公开的执行器扩展。选择保留原生 LocalSkillLoader/Viewer，不替换私有对象，独立唯一 run_financial_skill 执行入口。
- _batch_tool_calls 按 is_concurrency_safe 对连续调用分组，原生 Skill 成功且后续非并发安全执行工具才可调用；MiddlewareBase.on_acting捕获真实成功ToolResponse，不合成激活。
- Main ToolLoader.toolkit 旧路径启用 prepare_discovery、初始化官方搜索/Jev以及独立注册；新运行时移除。老Selector/Catalog算法和历史评测单测只供历史比对，不在新Runtime调用。原无状态RegistryMCPClient/native get_data/MCPGovernance/EvidenceCollector复用。

## 新架构
```mermaid
flowchart TD
    U[用户问题] --> L[AgentScope LLM]
    L --> S[原生 Skill Viewer]
    S --> L
    L --> R[唯一 run_financial_skill 批次]
    R --> V[白名单 JSON Schema Run预算]
    V --> B[部署业务Script: 固定接口 映射 分页 口径校验]
    B --> G[原MCPGovernance内部 native get_data]
    G --> D[原投资数据中台 Catalog TTL]
    G --> E[原EvidenceCollector]
    E --> B
    B --> L
    L --> F[最终回答 Guard Checker 原RunResult]
```

平台结构化数据经唯一固定执行入口；禁止模型侧 Search/Describe/get_data、运行时AKShare搜索和独立Tool注册、Jev。原公告/研报文档固定工具保留，不是底层接口发现。平台开启时不回退通用AKTools；平台关闭时不挂载脚本能力，历史单独配置的非平台能力不改。

## 部署业务能力（开发者可审计；Skill正文不向模型暴露底层接口）
|Skill|Script|固定底层接口|
|---|---|---|
|stock-quote|historical_quote|stock_hk_hist_em, stock_us_hist_em, stock_zh_a_hist_em|
|stock-quote|order_book|stock_bid_ask_em|
|stock-quote|current_quote|stock_zh_a_spot_em|
|stock-valuation|historical_valuation|stock_hk_indicator_eniu, stock_hk_valuation_baidu, stock_us_valuation_baidu, stock_value_em, stock_zh_valuation_baidu|
|stock-valuation|current_valuation|stock_hk_indicator_eniu, stock_hk_valuation_baidu, stock_us_valuation_baidu, stock_value_em, stock_zh_valuation_baidu|
|stock-valuation|valuation_percentile|stock_hk_indicator_eniu, stock_hk_valuation_baidu, stock_us_valuation_baidu, stock_value_em, stock_zh_valuation_baidu|
|stock-valuation|industry_valuation|stock_industry_pe_ratio_cninfo|
|stock-valuation|market_dividend_yield|stock_a_gxl_lg|
|stock-valuation|market_valuation|stock_market_pb_lg, stock_market_pe_lg|
|stock-financial|period_statement|stock_lrb_em, stock_xjll_em, stock_zcfz_bj_em, stock_zcfz_em|
|stock-financial|company_statement|stock_balance_sheet_by_report_em, stock_cash_flow_sheet_by_report_em, stock_profit_sheet_by_report_em|
|stock-financial|goodwill|stock_sy_jz_em|
|stock-financial|disclosure_schedule|stock_yysj_em|
|stock-flow|connect_holdings|stock_hsgt_stock_statistics_em|
|stock-flow|connect_flow|stock_hsgt_hist_em|
|stock-flow|exchange_rate|stock_sgt_reference_exchange_rate_szse|
|stock-flow|individual_flow|stock_fund_flow_individual_hist_em|
|stock-holder|shareholder_count|stock_zh_a_gdhs|
|stock-holder|holder_statistics|stock_gdfx_holding_statistics_em|
|stock-board|concept_index|stock_board_concept_index_ths|
|stock-board|concept_snapshot|stock_board_concept_info_ths|
|stock-board|industry_quote|stock_sector_spot|
|stock-board|industry_history|stock_board_industry_hist_em|
|stock-research|institution_research|stock_jgdy_tj_em|
|stock-research|analyst_rank|stock_analyst_rank_em|
|stock-issuance|ipo_return|stock_dxsyl_em|
|stock-issuance|ipo_subscription|stock_ipo_ths|
|stock-other|technical_breakout|stock_rank_cxg_ths|

28业务脚本，不声称覆盖全部392接口。新增业务必须开发阶段明确映射与Schema；无法适配如实说明，绝不恢复运行时发现。

## 安全、数据和证据
- PACKS 固定部署代码路径并校验文件来源，模型输入只可查白名单 Script 对象，不参与 import/路径/任意Python。Script参数Schema additionalProperties=false；每Script固定接口白名单，底层现有Catalog及MCP参数校验。
- 内部 get_data 仅 ScriptClient 的专用治理权限，实际不在模型 Toolkit/allowed_tools。每个请求和实际原生调用都计原预算；批最多8，页500、集合最多12页、单Script最多16上游调用及原整体时限。
- 结构化输出 records/values/labels/evidence_id/citation/complete/display_truncated。原完整Evidence、Source、Audit、SSE、JSONB、Guard/Checker/Receipt不变；明确主体/期间冲突不得替代；元数据/标签缺失或部分结果标partial，null非零。
- 估值统一业务键和原字段映射，PE/PB可组合；同一完整区间分位数为有限正值中小于等于最新值的比例，重复日期冲突拒绝，Decimal复算、原Evidence ID。属于确定性派生值，不伪造Calculation Receipt或自证通过。
- 原AgentScope Trace根/模型/工具Span下增加 Script及实际MCP子Span；发送/接收均按部署名单和Evidence ID校验，RunResult.meta.financial_script_runtime保留真实Skill激活、Script选择、实际接口/审计step/Evidence ID、耗时和provider usage；不外发完整输入、参数或原文。

## 验收对照
原20题/39目标事实及五个真实前置Run JSONL逐字节复制，复用旧 evaluate_facts 原值/同从句引用，新增meta路径与Script选择统计，不修改Gold。另5题当前PE、历史PE、分位、PE/PB组合、无需金融。固定合成数据不是市场事实。
旧 Jev 19/20、39/39原始、38/39引用、81轮、43,678 Token、P95 45.30s；PR58远端e4f63c8 19/20、39/39、38/39、116轮、46,675 Token、61.80s；未推送完整优化505a8c9 20/20、39/39、39/39、79轮、28,975 Token、31.91s（1289+859测试通过）。新架构比较全部基线。


### Run 内原始快照（非跨 Run 缓存）

首次从中台取得的、参数与原始 Evidence 一致、非空且质量/分页校验通过的底层数据页，是本 Run 对该查询的观察快照。Key 为接口名、规范化底层参数与分页偏移；后续任何已授权 Script 对同一 Key 的查询复用该页原 Evidence，不再请求 MCP。用户说“最新”是首次查询最新可得数据，而非每个不同 Script 都重新获取。实时行情同样标注首次取数时间，不把复用结果冒充第二次实时读数；明确需要再次获取时指定 refresh=true，首次读取传入原生 cache_mode=refresh，并作废该接口参数之前缓存的全部页。失败、空结果、契约/元数据/分页不可信的页不复用。Run 结束释放快照映射，中台缓存及 TTL 策略完全不改；映射只持有已有 ToolRecord/Evidence 引用，不额外长期保存解析后的 DataFrame/行副本。每个 Script 仍独立审计，复用保留原 Evidence ID 和原审计 step，Trace 区分 reused 与真实底层读取。每页返回计数和偏移已达到 total_rows 时结束；中台 truncated 表示该响应不是完整原表，非零偏移最后一页也为 true，不据此额外读取空页。历史分位仍须充分覆盖请求区间，否则不计算。
