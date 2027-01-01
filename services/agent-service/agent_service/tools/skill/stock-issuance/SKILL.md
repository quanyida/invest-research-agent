---
name: stock-issuance
description: 新股发行价、打新收益率、申购中签与上市信息。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 新股发行价、打新收益率、申购中签与上市信息。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-issuance", "script": "ipo_return", "params": {"symbol": "688123", "fields": ["发行价"]}}]

## 可执行业务与参数

### ipo_return
东方财富打新收益率表：发行价、发行规模、中签率和上市日期
参数（必填标*）：
- symbol*：string 股票代码
- fields：array 所需指标；不填则提供可用原始字段；可选值：发行价/最新价/网上-发行中签率/网下-配售中签率/总发行数量/首日涨幅/上市日期

### ipo_subscription
同花顺新股申购与中签明细
参数（必填标*）：
- symbol*：string
- market：string ；可选值：全部A股/沪市主板/深市主板/创业板/科创板/京市主板；默认 '全部A股'

### corporate_events
重大合同、分红及回购事件，分红按报告期，其余按公告日期
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD
- kind*：string ；可选值：contract/dividend/buyback

### corporate_events_governance_events
对外担保与公司诉讼，按披露市场和日期范围。适用组合（需填写其参数）：guarantee/cninfo/A: scope,start_date,end_date；lawsuit/cninfo/A: scope,start_date,end_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：guarantee/lawsuit
- source：string 数据来源，歧义时必须指定；可选值：cninfo；默认 'cninfo'
- market：string 数据适用市场；可选值：A；默认 'A'
- scope*：string 目标市场或披露范围；可选值：全部/深市主板/沪市/创业板/科创板
- start_date*：string 查询起始日期
- end_date*：string 查询结束日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### market_calendar_publication_calendar
财报披露、分红日历、停复牌、公司动态提醒，区分日历和实际报告。适用组合（需填写其参数）：financial_publication/baidu/A: date；scheduled_reporting/cninfo/A: scope,report_date；dividend/baidu/A: date；suspension/baidu/A: date；company_events/eastmoney/A: date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：financial_publication/scheduled_reporting/dividend/suspension/company_events
- source：string 数据来源，歧义时必须指定；可选值：baidu/cninfo/eastmoney
- market：string 数据适用市场；可选值：A；默认 'A'
- date：string 原始数据所要求的日期
- scope：string 目标市场或披露范围；可选值：沪深京/深市/深主板/创业板/沪市/沪主板/科创板/北交所
- report_date：string 报告期末日期；按报告期末日期或年末日期输入
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### corporate_events_dividend_distribution
历史分红送配以及市场分红列表，A/B/H股口径独立。适用组合（需填写其参数）：market_distribution/eastmoney/A: report_date；company_distribution/ths/A: symbol；company_distribution/ths/HK: symbol；market_history/sina/A: 无其它参数；company_distribution_kind/sina/A: symbol,category,date；company_distribution/cninfo/A: symbol；company_distribution/eastmoney/HK: symbol
参数（必填标*）：
- kind*：string 业务数据类别；可选值：market_distribution/company_distribution/market_history/company_distribution_kind
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/ths/sina/cninfo
- market：string 数据适用市场；可选值：A/HK
- report_date：string 报告期末日期
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- category：string 业务类别；可选值：dividend/rights
- date：string 原始数据所要求的日期；all 表示不限
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### issuance_company_issuance
公司IPO及配股增发方案，区分发行阶段和数据来源。适用组合（需填写其参数）：rights_offer/cninfo/A: symbol,start_date,end_date；ipo_profile/cninfo/A: symbol；ipo_profile/sina/A: symbol；additional_issue/sina/A: symbol
参数（必填标*）：
- kind*：string 业务数据类别；可选值：rights_offer/ipo_profile/additional_issue
- source：string 数据来源，歧义时必须指定；可选值：cninfo/sina
- market：string 数据适用市场；可选值：A；默认 'A'
- symbol*：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- fields：array 可选原始字段；不填返回该数据集默认字段

### issuance_ipo_lifecycle
IPO辅导、申报、审核、注册及上市、申购，按阶段及交易板区分。适用组合（需填写其参数）：subscription/eastmoney/A: scope；subscription/ths/HK: 无其它参数；review_meeting/eastmoney/A: 无其它参数；tutoring/eastmoney/A: 无其它参数；filing/eastmoney/A: 无其它参数；registry_review/eastmoney/A: 无其它参数；registry_review/eastmoney/STAR: 无其它参数；registry_review/eastmoney/CHINEXT: 无其它参数；registry_review/eastmoney/SH: 无其它参数；registry_review/eastmoney/SZ: 无其它参数；registry_review/eastmoney/BJ: 无其它参数；eligible_neeq/eastmoney/NEEQ: 无其它参数；all_additional_issues/eastmoney/A: 无其它参数；all_rights_offers/eastmoney/A: 无其它参数；first_day_trading/ths/A: 无其它参数；related_beneficiaries/ths/A: 无其它参数；review_passed/cninfo/A: 无其它参数；new_issues/cninfo/A: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：subscription/review_meeting/tutoring/filing/registry_review/eligible_neeq/all_additional_issues/all_rights_offers/first_day_trading/related_beneficiaries/review_passed/new_issues
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/ths/cninfo
- market：string 数据适用市场；可选值：A/HK/STAR/CHINEXT/SH/SZ/BJ/NEEQ
- scope：string 目标市场或披露范围；可选值：all/sh_main/star/sz_main/chinext/bj
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### listing_status_listing_changes
证券上市状态、退市停牌、风险警示、名称变更及新股名单。适用组合（需填写其参数）：suspension/eastmoney/A: trade_date；delisting/szse/SZ: status；delisting/sse/SH: scope；risk_warning/eastmoney/A: 无其它参数；delisted_quotes/eastmoney/A: 无其它参数；former_names/sina/A: symbol；name_changes/szse/SZ: category；new_listings/sina/A: 无其它参数；new_listings/eastmoney/A: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：suspension/delisting/risk_warning/delisted_quotes/former_names/name_changes/new_listings
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/szse/sse/sina
- market：string 数据适用市场；可选值：A/SZ/SH
- trade_date：string 交易日期
- status：string 业务状态；可选值：暂停上市公司/终止上市公司
- scope：string 目标市场或披露范围；可选值：全部/沪市/科创板
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- category：string 业务类别；可选值：全称变更/简称变更
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
