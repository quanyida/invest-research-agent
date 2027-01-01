---
name: stock-flow
description: 沪深港通个股持股、北/南向历史资金流、深港通参考汇率、个股资金流。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 沪深港通个股持股、北/南向历史资金流、深港通参考汇率、个股资金流。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-flow", "script": "connect_holdings", "params": {"symbol": "00700", "direction": "南向持股", "start_date": "20261112", "fields": ["当日收盘价"]}}]

## 可执行业务与参数

### connect_holdings
沪深港通每日个股持股统计（南向港股、北向A股），含当日收盘价
参数（必填标*）：
- symbol*：string 证券代码
- direction*：string north北向、sh沪股通、sz深股通、south南向；可选值：north/sh/sz/south
- source：string ；可选值：eastmoney；默认 'eastmoney'
- market：string ；可选值：AH/A/HK；默认 'AH'
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array 所需指标；不填则提供可用原始字段；可选值：当日收盘价/当日涨跌幅/持股数量/持股市值/持股数量占发行股百分比

### connect_flow
沪深港通历史成交净买额和资金流向（方向严格区分）
参数（必填标*）：
- direction*：string north北向、sh沪股通、sz深股通、south南向、hk_sh港股通沪、hk_sz港股通深；可选值：north/sh/sz/south/hk_sh/hk_sz
- source：string ；可选值：eastmoney；默认 'eastmoney'
- market：string ；可选值：AH；默认 'AH'
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array 所需指标；不填则提供可用原始字段；可选值：当日成交净买额/买入成交额/卖出成交额/当日资金流入/当日余额/历史累计净买额/持股市值

### exchange_rate
港股通参考汇率/结算汇兑比率，明确沪市SH或深市SZ，参考与结算不混用。按日期过滤；side选择买入/卖出/双边，fields可投影原始字段。
参数（必填标*）：
- exchange*：string ；可选值：SH/SZ
- rate_type：string ；可选值：reference/settlement；默认 'reference'
- date：string YYYYMMDD or YYYY-MM-DD
- side：string ；可选值：buy/sell/both；默认 'buy'
- fields：array

### individual_flow
A股个股历史资金流，按日期筛选
参数（必填标*）：
- symbol*：string A股代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array

### margin_financing
指定日期个股两融明细
参数（必填标*）：
- symbol*：string 证券代码
- date*：string YYYYMMDD or YYYY-MM-DD

### dragon_tiger_events
指定证券龙虎榜明细，按交易日期范围
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD

### block_trade_events
指定证券大宗交易明细，按交易日期范围
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD

### capital_flow_flow_ranking
资金流排名，按个股、行业、概念和统计区间区分来源。适用组合（需填写其参数）：individual/ths/A: window；concept/ths/A: window；industry/ths/A: window；individual/eastmoney/A: window；sector/eastmoney/A: window,category；main_force/eastmoney/A: scope；industry_members/eastmoney/A: industry,window
参数（必填标*）：
- kind*：string 业务数据类别；可选值：individual/concept/industry/sector/main_force/industry_members
- source：string 数据来源，歧义时必须指定；可选值：ths/eastmoney
- market：string 数据适用市场；可选值：A；默认 'A'
- window：string 统计区间；不是财报报告期；可选值：today/3d/5d/10d/20d
- category：string 业务类别；可选值：industry/concept/region
- scope：string 目标市场或披露范围；可选值：全部股票/沪深A股/沪市A股/科创板/深市A股/创业板/沪市B股/深市B股
- industry：string 行业名称
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### capital_flow_flow_series
大盘、行业或概念历史资金流及港股通分时，不混合口径。适用组合（需填写其参数）：market_history/eastmoney/A: 无其它参数；industry_history/eastmoney/A: board；concept_history/eastmoney/A: board；connect_intraday/eastmoney/AH: direction；connect_snapshot/eastmoney/AH: 无其它参数；large_orders/ths/A: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：market_history/industry_history/concept_history/connect_intraday/connect_snapshot/large_orders
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/ths
- market：string 数据适用市场；可选值：A/AH
- board：string 板块名称或官方板块代码
- direction：string 资金或持股方向；可选值：north/south
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### margin_financing_market_financing
交易所两融市场汇总、报告历史、账户统计。适用组合（需填写其参数）：accounts/eastmoney/A: 无其它参数；summary/szse/SZ: trade_date；summary/bse/BJ: trade_date；summary_range/sse/SH: start_date,end_date；historical_report/jin10/SH: 无其它参数；historical_report/jin10/SZ: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：accounts/summary/summary_range/historical_report
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/szse/bse/sse/jin10
- market：string 数据适用市场；可选值：A/SZ/BJ/SH
- trade_date：string 交易日期
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- fields：array 可选原始字段；不填返回该数据集默认字段

### margin_financing_margin_eligibility
融资融券标的证券、保证金比例名单。适用组合（需填写其参数）：eligible/szse/SZ: trade_date；eligible/bse/BJ: trade_date；margin_ratio/pingan/A: exchange,trade_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：eligible/margin_ratio
- source：string 数据来源，歧义时必须指定；可选值：szse/bse/pingan
- market：string 数据适用市场；可选值：SZ/BJ/A
- trade_date*：string 交易日期
- exchange：string 交易所；可选值：深市/沪市/北交所
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### dragon_tiger_dragon_tiger_company
龙虎榜个股上榜日、指定日买卖详情；按公司及日期。适用组合（需填写其参数）：appearance_dates/eastmoney/A: symbol；daily_security_detail/eastmoney/A: symbol,trade_date,side；daily_market_detail/sina/A: trade_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：appearance_dates/daily_security_detail/daily_market_detail
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/sina
- market：string 数据适用市场；可选值：A；默认 'A'
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- trade_date：string 交易日期
- side：string 买入或卖出；可选值：buy/sell
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### dragon_tiger_dragon_tiger_statistics
龙虎榜机构、个股、营业部统计与排名，明确统计区间和来源。适用组合（需填写其参数）：security_statistics/eastmoney/A: window；institution_daily/eastmoney/A: start_date,end_date；institution_tracking/eastmoney/A: window；active_branches_daily/eastmoney/A: start_date,end_date；branch_history/eastmoney/A: branch_id；branch_ranking/eastmoney/A: window；branch_statistics/eastmoney/A: window；most_appearances/ths/A: 无其它参数；capital_strength/ths/A: 无其它参数；joint_trading_strength/ths/A: 无其它参数；security_statistics/sina/A: window；branch_statistics/sina/A: window；institution_tracking/sina/A: window；institution_details/sina/A: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：security_statistics/institution_daily/institution_tracking/active_branches_daily/branch_history/branch_ranking/branch_statistics/most_appearances/capital_strength/joint_trading_strength/institution_details
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/ths/sina
- market：string 数据适用市场；可选值：A；默认 'A'
- window：string 统计区间；不是财报报告期；可选值：1m/3m/6m/1y/5d/10d/30d/60d
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- branch_id：string 营业部标识（须由官方列表取得）
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### trade_events_block_trade_statistics
大宗交易市场统计、每日明细、每日汇总、活跃个股和营业部。适用组合（需填写其参数）：market_statistics/eastmoney/A: 无其它参数；daily_details/eastmoney/A: category,start_date,end_date；daily_statistics/eastmoney/A: start_date,end_date；active_securities/eastmoney/A: window；active_branches/eastmoney/A: window；branch_ranking/eastmoney/A: window
参数（必填标*）：
- kind*：string 业务数据类别；可选值：market_statistics/daily_details/daily_statistics/active_securities/active_branches/branch_ranking
- source：string 数据来源，歧义时必须指定；可选值：eastmoney；默认 'eastmoney'
- market：string 数据适用市场；可选值：A；默认 'A'
- category：string 业务类别；可选值：A股/B股/基金/债券
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- window：string 统计区间；不是财报报告期；可选值：1m/3m/6m/1y/today/3d/5d/10d/30d
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
