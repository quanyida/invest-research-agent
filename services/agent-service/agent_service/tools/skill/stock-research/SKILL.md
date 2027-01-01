---
name: stock-research
description: 机构调研统计、分析师年度指数排行；原文研报另用金融原文工作流。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 机构调研统计、分析师年度指数排行；原文研报另用金融原文工作流。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-research", "script": "institution_research", "params": {"symbol": "600519", "start_date": "20261101", "fields": ["接待机构数量"]}}]

## 可执行业务与参数

### institution_research
东方财富机构调研统计，自指定起始日期查询某公司接待机构数量
参数（必填标*）：
- symbol*：string A股代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- fields：array 所需指标；不填则提供可用原始字段；可选值：接待机构数量/接待日期/公告日期/接待方式/接待地点

### analyst_rank
东方财富指定年份分析师指数排行榜，按序号定位；缺序号不得声称榜首已证实
参数（必填标*）：
- year*：string
- rank：integer ；默认 1
- source：string ；可选值：eastmoney；默认 'eastmoney'
- market：string ；可选值：A；默认 'A'

### company_news
个股新闻标题、真实链接、发布日期
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- keyword：string

### research_forecasts
机构盈利预测汇总（非实际财务数据）
参数（必填标*）：
- symbol*：string 证券代码
- kind：string ；可选值：eps/profit；默认 'eps'

### investor_qa
互动易提问和回答（按提问日期）
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD

### earnings_updates_disclosure_index
公告及报告目录元信息；只返回来源记录，不把链接冒充已读PDF。适用组合（需填写其参数）：star_reports/eastmoney/STAR: first_page,last_page；market_notices/eastmoney/A: category,date；company_notices/eastmoney/A: symbol,category,start_date,end_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：star_reports/market_notices/company_notices
- source：string 数据来源，歧义时必须指定；可选值：eastmoney；默认 'eastmoney'
- market：string 数据适用市场；可选值：STAR/A
- first_page：integer 来源起始页
- last_page：integer 来源结束页
- category：string 业务类别；可选值：all/major/financial/finance/risk/restructuring/change/holdings
- date：string 原始数据所要求的日期
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### research_forecasts_forecast_ratings
机构投资评级、港美目标价、行业及港股盈利预测。适用组合（需填写其参数）：investment_rating/cninfo/A: date；target_price/ushknews/global: scope；industry_consensus/eastmoney/A: industry；company_consensus/etnet/HK: symbol,category；recommendation_ranking/sina/A: category；company_recommendations/sina/A: symbol
参数（必填标*）：
- kind*：string 业务数据类别；可选值：investment_rating/target_price/industry_consensus/company_consensus/recommendation_ranking/company_recommendations
- source：string 数据来源，歧义时必须指定；可选值：cninfo/ushknews/eastmoney/etnet/sina
- market：string 数据适用市场；可选值：A/global/HK
- date：string 原始数据所要求的日期
- scope：string 目标市场或披露范围；可选值：US/HK
- industry：string 行业名称；all 表示不限
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- category：string 业务类别；可选值：评级总览/去年度业绩表现/综合盈利预测/盈利预测概览/最新投资评级/上调评级股票/下调评级股票/股票综合评级/首次评级股票/目标涨幅排名/机构关注度/行业关注度
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### investor_relations_investor_interactions
互动易问题回答、上证e互动；按平台、提问标识或公司获取。适用组合（需填写其参数）：answer/cninfo/A: question_id；qa/sse/A: symbol
参数（必填标*）：
- kind*：string 业务数据类别；可选值：answer/qa
- source：string 数据来源，歧义时必须指定；可选值：cninfo/sse
- market：string 数据适用市场；可选值：A；默认 'A'
- question_id：string 互动平台提问标识
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- fields：array 可选原始字段；不填返回该数据集默认字段

### search_news_market_headlines
市场新闻、财经早餐及快讯；原文证据与摘要不同。适用组合（需填写其参数）：news_feed/caixin/global: 无其它参数；breakfast/eastmoney/global: 无其它参数；news_feed/eastmoney/global: 无其它参数；news_feed/sina/global: 无其它参数；news_feed/futu/global: 无其它参数；news_feed/ths/global: 无其它参数；telegraph/cls/global: category
参数（必填标*）：
- kind*：string 业务数据类别；可选值：news_feed/breakfast/telegraph
- source：string 数据来源，歧义时必须指定；可选值：caixin/eastmoney/sina/futu/ths/cls
- market：string 数据适用市场；可选值：global；默认 'global'
- category：string 业务类别；可选值：all/important
- fields：array 可选原始字段；不填返回该数据集默认字段

### research_activity_research_detail
机构调研详细记录及分析师跟踪详情。适用组合（需填写其参数）：institution_visit_details/eastmoney/A: date；analyst_tracking/eastmoney/A: analyst_id,category
参数（必填标*）：
- kind*：string 业务数据类别；可选值：institution_visit_details/analyst_tracking
- source：string 数据来源，歧义时必须指定；可选值：eastmoney；默认 'eastmoney'
- market：string 数据适用市场；可选值：A；默认 'A'
- date：string 原始数据所要求的日期
- analyst_id：string 分析师标识（须由排名列表取得）
- category：string 业务类别；可选值：最新跟踪成分股/历史跟踪成分股/历史指数
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
