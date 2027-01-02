---
name: stock-holder
description: 股东户数、十大股东统计和持股变化（不是港股通个股持股）。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 股东户数、十大股东统计和持股变化（不是港股通个股持股）。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-holder", "script": "shareholder_count", "params": {"symbol": "600519", "date": "20240930"}}]

## 可执行业务与参数

### shareholder_count
查询指定日期股东户数及变化
参数（必填标*）：
- symbol*：string A股代码
- date*：string 报告期末 YYYYMMDD 或 YYYY-MM-DD

### holder_statistics
指定报告期十大股东持股统计，不混同沪深港通个股持股
参数（必填标*）：
- date*：string 报告期末 YYYYMMDD 或 YYYY-MM-DD
- holder：string 股东名称，可选

### top_holders
指定期十大股东或十大流通股东
参数（必填标*）：
- symbol*：string 证券代码
- date*：string 报告期末 YYYYMMDD 或 YYYY-MM-DD
- kind：string ；可选值：all/free_float；默认 'all'

### security_pledges
指定证券股权质押记录，按公告日期范围
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD

### security_unlocks
指定证券限售解禁批次，按解禁时间范围
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD

### connect_holdings_connect_hold_detail
北向/南向机构排名、个股持股和历史持股记录。适用组合（需填写其参数）：institution_ranking/eastmoney/AH: direction,start_date,end_date；security_holding/eastmoney/AH: symbol；security_holding_history/eastmoney/A: symbol,start_date,end_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：institution_ranking/security_holding/security_holding_history
- source：string 数据来源，歧义时必须指定；可选值：eastmoney；默认 'eastmoney'
- market：string 数据适用市场；可选值：AH/A
- direction：string 资金或持股方向；可选值：north/sh/sz/south
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- fields：array 可选原始字段；不填返回该数据集默认字段

### ownership_events_capital_changes
股本变动、股本结构、控制人、股东大会与一致行动人。适用组合（需填写其参数）：capital_history/cninfo/A: symbol,start_date,end_date；capital_structure/eastmoney/A: symbol；shareholder_meetings/eastmoney/A: 无其它参数；market_capital_changes/cninfo/A: scope；controller_changes/cninfo/A: category；concert_parties/eastmoney/A: report_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：capital_history/capital_structure/shareholder_meetings/market_capital_changes/controller_changes/concert_parties
- source：string 数据来源，歧义时必须指定；可选值：cninfo/eastmoney
- market：string 数据适用市场；可选值：A；默认 'A'
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- scope：string 目标市场或披露范围；可选值：深市主板/沪市/创业板/科创板/北交所/全部
- category：string 业务类别；可选值：单独控制/实际控制人/一致行动人/家族控制/全部
- report_date：string 报告期末日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### share_pledges_pledge_statistics
股权质押市场、比例、明细、机构及行业分布，区分统计口径。适用组合（需填写其参数）：market_overview/eastmoney/A: 无其它参数；pledge_ratio/eastmoney/A: date；pledge_ratio/chinaclear/A: date；shareholder_detail/eastmoney/A: 无其它参数；broker_distribution/eastmoney/A: 无其它参数；bank_distribution/eastmoney/A: 无其它参数；industry_ratio/eastmoney/A: 无其它参数；mortgage_disclosures/cninfo/A: date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：market_overview/pledge_ratio/shareholder_detail/broker_distribution/bank_distribution/industry_ratio/mortgage_disclosures
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/chinaclear/cninfo
- market：string 数据适用市场；可选值：A；默认 'A'
- date：string 原始数据所要求的日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### ownership_events_insider_changes
内部交易、董监高及股东增减持、人员明细与交易所披露。适用组合（需填写其参数）：insider_trades/xueqiu/A: 无其它参数；market_holding_changes/eastmoney/A: change；management_changes/ths/A: symbol；shareholder_changes/ths/A: symbol；management_disclosures/sse/SH: scope；management_disclosures/szse/SZ: scope；management_disclosures/bse/BJ: scope；market_management_changes/cninfo/A: change；market_management_details/eastmoney/A: 无其它参数；person_changes/eastmoney/A: symbol,person
参数（必填标*）：
- kind*：string 业务数据类别；可选值：insider_trades/market_holding_changes/management_changes/shareholder_changes/management_disclosures/market_management_changes/market_management_details/person_changes
- source：string 数据来源，歧义时必须指定；可选值：xueqiu/eastmoney/ths/sse/szse/bse/cninfo
- market：string 数据适用市场；可选值：A/SH/SZ/BJ
- change：string 股东持股变化类型；可选值：全部/股东增持/股东减持/increase/decrease
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- scope：string 目标市场或披露范围
- person：string 人员姓名
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### shareholders_holder_analysis
十大股东/流通股东的变动、持股分析、明细、统计与协同。适用组合（需填写其参数）：free_float_change/eastmoney/A: report_date；all_holder_change/eastmoney/A: report_date；free_float_analysis/eastmoney/A: report_date；all_holder_analysis/eastmoney/A: report_date；free_float_detail/eastmoney/A: report_date；all_holder_detail/eastmoney/A: report_date,holder_category,change；free_float_statistics/eastmoney/A: report_date；free_float_teamwork/eastmoney/A: holder_category；all_holder_teamwork/eastmoney/A: holder_category；holder_count_detail/eastmoney/A: symbol；holder_count_market/cninfo/A: report_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：free_float_change/all_holder_change/free_float_analysis/all_holder_analysis/free_float_detail/all_holder_detail/free_float_statistics/free_float_teamwork/all_holder_teamwork/holder_count_detail/holder_count_market
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/cninfo
- market：string 数据适用市场；可选值：A；默认 'A'
- report_date：string 报告期末日期
- holder_category：string 股东分类；可选值：个人/基金/QFII/社保/券商/信托/全部
- change：string 股东持股变化类型；可选值：新进/增加/不变/减少
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### shareholders_company_ownership
股东历史、机构持股及基金持仓，分别按证券、报告期、基金标识查询。适用组合（需填写其参数）：free_float_history/sina/A: symbol；fund_holders/sina/A: symbol；major_holder_history/sina/A: symbol；institutional_market/sina/A: report_date；institutional_company/sina/A: symbol,report_date；institutional_positions/eastmoney/A: investor_type,report_date；fund_portfolio/eastmoney/A: fund_code,report_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：free_float_history/fund_holders/major_holder_history/institutional_market/institutional_company/institutional_positions/fund_portfolio
- source：string 数据来源，歧义时必须指定；可选值：sina/eastmoney
- market：string 数据适用市场；可选值：A；默认 'A'
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- report_date：string 报告期末日期
- investor_type：string 投资者类别；可选值：基金持仓/QFII持仓/社保持仓/券商持仓/保险持仓/信托持仓
- fund_code：string 基金代码
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### restricted_share_unlocks_restricted_release
限售股解禁历史、批次、市场明细和解禁股东。适用组合（需填写其参数）：security_history/sina/A: symbol；market_summary/eastmoney/A: scope,start_date,end_date；market_details/eastmoney/A: start_date,end_date；security_shareholders/eastmoney/A: symbol,date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：security_history/market_summary/market_details/security_shareholders
- source：string 数据来源，歧义时必须指定；可选值：sina/eastmoney
- market：string 数据适用市场；可选值：A；默认 'A'
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- scope：string 目标市场或披露范围；可选值：全部股票/沪市A股/科创板/深市A股/创业板/京市A股
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- date：string 原始数据所要求的日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
