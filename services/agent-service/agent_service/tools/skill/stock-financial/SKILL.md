---
name: stock-financial
description: 指定报告期利润表、资产负债表、现金流量表、个股历史财报、商誉及预约披露。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 指定报告期利润表、资产负债表、现金流量表、个股历史财报、商誉及预约披露。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-financial", "script": "period_statement", "params": {"symbol": "600519", "date": "20240331", "statement": "income", "fields": ["净利润"]}}]

## 可执行业务与参数

### period_statement
东方财富指定报告期全市场截面；锁定 AKShare stock_lrb_em 原始净利润列来自 PARENT_NETPROFIT（归母），勿与合并净利润或单季度混用；单公司历史财报优先company_history
参数（必填标*）：
- symbol*：string A股六位代码
- date*：string 报告期末日期
- statement*：string 利润表/资产负债表/现金流量表；可选值：income/balance/cash_flow
- market：string ；可选值：A/BJ；默认 'A'
- source：string ；可选值：eastmoney；默认 'eastmoney'
- fields：array 所需指标；不填则提供可用原始字段；可选值：货币资金/总资产/经营活动现金流量净额/总负债/序号/股票代码/股票简称/净利润/净利润同比/营业总收入/营业总收入同比/营业总支出-营业支出/营业总支出-销售费用/营业总支出-管理费用/营业总支出-财务费用/营业总支出-营业总支出/营业利润/利润总额/公告日期/资产-货币资金/资产-应收账款/资产-存货/资产-总资产/资产-总资产同比/负债-应付账款/负债-总负债/负债-预收账款/负债-总负债同比/资产负债率/股东权益合计/净现金流-净现金流/净现金流-同比增长/经营性现金流-现金流量净额/经营性现金流-净现金流占比/投资性现金流-现金流量净额/投资性现金流-净现金流占比/融资性现金流-现金流量净额/融资性现金流-净现金流占比/total_operating_revenue/net_profit/total_assets/total_liabilities/cash/operating_cash_flow

### goodwill
个股商誉减值明细（商誉金额不是商誉减值）
参数（必填标*）：
- symbol*：string A股六位代码
- date*：string 报告期末
- fields：array 所需指标；不填则提供可用原始字段；可选值：商誉/商誉减值/商誉占净资产比例/商誉减值占净资产比例/净利润/商誉减值占净利润比例

### disclosure_schedule
东方财富年报季报预约披露时间，首次预约/变更/实际披露日分别保留
参数（必填标*）：
- symbol*：string A股六位代码
- date*：string 报告期末
- market：string ；可选值：A/SH/STAR/SZ/CHINEXT/BJ/ST；默认 'A'
- source：string ；可选值：eastmoney；默认 'eastmoney'

### company_profile
A股或港股公司概况
参数（必填标*）：
- symbol*：string 证券代码
- market：string ；可选值：A/HK；默认 'A'

### business_segments
主营构成及报告期数据
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- classification：string
- fields：array

### financial_indicators
指定报告期主要财务指标；annual 从报告期数据筛选年末，single_quarter 为单季度
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array
- period_basis：string ；可选值：reported/annual/single_quarter；默认 'reported'

### earnings_updates
公司业绩预告或快报，不能当作正式财报
参数（必填标*）：
- symbol*：string 证券代码
- date*：string 报告期末 YYYYMMDD 或 YYYY-MM-DD
- kind*：string ；可选值：forecast/flash

### company_statement
单公司三大财报：统一证券、statement、市场、报告期范围与period_basis。默认东财；A股可指定新浪、同花顺或东财退市公司数据。同比/单季/累计、母公司与合并口径不能猜测。THS quarter仅为原始报告期选择；替代来源fields须用原始字段，THS可按原始metric_name过滤；不伪造统一字段或单位。
参数（必填标*）：
- symbol*：string 证券代码
- statement*：string 利润表/资产负债表/现金流量表；可选值：income/balance/cash_flow
- start_date：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- market：string ；可选值：A/HK/US；默认 'A'
- source：string ；可选值：auto/eastmoney/sina/ths；默认 'auto'
- period_basis：string ；可选值：reported/annual/single_quarter/cumulative；默认 'reported'
- report_scope：string 仅原始报告口径，不能要求未证明的合并/母公司口径；可选值：as_reported；默认 'as_reported'
- listing_status：string ；可选值：listed/delisted；默认 'listed'
- quarter：string ；可选值：q1/q2/q3/q4
- metric_name：string 长表原始科目名称
- fields：array

### company_profile_company_reference
公司主营介绍、个股概况、证券资料，按市场和来源区分。适用组合（需填写其参数）：business_description/ths/A: symbol；security_profile/eastmoney/A: symbol；company_profile/xueqiu/A: symbol；company_profile/xueqiu/US: symbol；company_profile/xueqiu/HK: symbol；security_profile/eastmoney/HK: symbol
参数（必填标*）：
- kind*：string 业务数据类别；可选值：business_description/security_profile/company_profile
- source：string 数据来源，歧义时必须指定；可选值：ths/eastmoney/xueqiu
- market：string 数据适用市场；可选值：A/US/HK
- symbol*：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- fields：array 可选原始字段；不填返回该数据集默认字段

### company_profile_company_industry
行业分类标准、行业归属历史和申万行业分类。适用组合（需填写其参数）：classification/cninfo/A: classification；classification_changes/cninfo/A: symbol,start_date,end_date；classification_history/shenwan/A: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：classification/classification_changes/classification_history
- source：string 数据来源，歧义时必须指定；可选值：cninfo/shenwan
- market：string 数据适用市场；可选值：A；默认 'A'
- classification：string 该数据集的分类口径；可选值：证监会行业分类标准/巨潮行业分类标准/申银万国行业分类标准/新财富行业分类标准/国资委行业分类标准/巨潮产业细分标准/天相行业分类标准/全球行业分类标准
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### financial_indicators_goodwill_statistics
商誉市场、行业和公司账面数据及减值预测（不等同实际减值）。适用组合（需填写其参数）：market_goodwill/eastmoney/A: 无其它参数；impairment_forecast/eastmoney/A: report_date；company_goodwill/eastmoney/A: report_date；industry_goodwill/eastmoney/A: report_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：market_goodwill/impairment_forecast/company_goodwill/industry_goodwill
- source：string 数据来源，歧义时必须指定；可选值：eastmoney；默认 'eastmoney'
- market：string 数据适用市场；可选值：A；默认 'A'
- report_date：string 报告期末日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### financial_indicators_indicator_sources
不同来源的个股财务摘要、财务指标和券商业绩；明确报告周期。适用组合（需填写其参数）：abstract/sina/A: symbol；key_indicators/ths/A: symbol,period；analysis_indicators/sina/A: symbol,year_from；analysis_indicators/eastmoney/HK: symbol,period；analysis_indicators/eastmoney/US: symbol,period；latest_indicators/eastmoney/HK: symbol；broker_monthly/eastmoney/A: date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：abstract/key_indicators/analysis_indicators/latest_indicators/broker_monthly
- source：string 数据来源，歧义时必须指定；可选值：sina/ths/eastmoney
- market：string 数据适用市场；可选值：A/HK/US
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- period：string 统计或报告周期；可选值：reported/q1/q2/q3/q4/annual/single_quarter/cumulative
- year_from：string 起始年份
- date：string 原始数据所要求的日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### peer_comparison_peer_metrics
同行公司成长性、规模、估值、杜邦分析比较；返回的是比较组而非目标公司历史。适用组合（需填写其参数）：growth/eastmoney/A: symbol；dupont/eastmoney/A: symbol；growth/eastmoney/HK: symbol；scale/eastmoney/A: symbol；scale/eastmoney/HK: symbol；valuation/eastmoney/A: symbol；valuation/eastmoney/HK: symbol
参数（必填标*）：
- kind*：string 业务数据类别；可选值：growth/dupont/scale/valuation
- source：string 数据来源，歧义时必须指定；可选值：eastmoney；默认 'eastmoney'
- market：string 数据适用市场；可选值：A/HK
- symbol*：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- fields：array 可选原始字段；不填返回该数据集默认字段

### financial_indicators_market_results
市场财报业绩指标汇总，非三大报表。适用组合（需填写其参数）：market_performance/eastmoney/A: report_date
参数（必填标*）：
- kind：string 业务数据类别；可选值：market_performance；默认 'market_performance'
- source：string 数据来源，歧义时必须指定；可选值：eastmoney；默认 'eastmoney'
- market：string 数据适用市场；可选值：A；默认 'A'
- report_date*：string 报告期末日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
