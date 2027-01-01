---
name: stock-board
description: 新浪行业板块、同花顺概念板块行情、历史指数点位、公司家数。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 新浪行业板块、同花顺概念板块行情、历史指数点位、公司家数。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-board", "script": "concept_index", "params": {"concept": "阿里巴巴概念", "start_date": "20250321", "fields": ["开盘价"]}}]

## 可执行业务与参数

### concept_index
同花顺概念板块指数指定交易日/区间，点位不是个股价格
参数（必填标*）：
- concept*：string 官方概念板块名
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array 所需指标；不填则提供可用原始字段；可选值：开盘价/最高价/最低价/收盘价/成交量/成交额

### concept_snapshot
同花顺概念板块当前信息，项目如涨跌幅
参数（必填标*）：
- concept*：string
- item：string

### industry_quote
新浪行业板块行情、公司家数等，按板块名定位
参数（必填标*）：
- industry*：string 官方新浪行业名称
- fields：array 所需指标；不填则提供可用原始字段；可选值：公司家数/平均价格/涨跌幅/总成交量/总成交额

### industry_history
东方财富行业板块日线历史
参数（必填标*）：
- industry*：string
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array 所需指标；不填则提供可用原始字段；可选值：开盘/收盘/最高/最低/涨跌幅/成交量/成交额

### board_list
行业或概念板块列表
参数（必填标*）：
- kind*：string ；可选值：concept/industry
- keyword：string

### board_members
行业或概念成分股
参数（必填标*）：
- kind*：string ；可选值：concept/industry
- board*：string
- symbol：string 证券代码

### boards_board_taxonomy
同花顺行业、概念板块代码和概念题材时间表。适用组合（需填写其参数）：concept_codes/ths/A: 无其它参数；industry_codes/ths/A: 无其它参数；concept_timeline/ths/A: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：concept_codes/industry_codes/concept_timeline
- source：string 数据来源，歧义时必须指定；可选值：ths；默认 'ths'
- market：string 数据适用市场；可选值：A；默认 'A'
- fields：array 可选原始字段；不填返回该数据集默认字段

### boards_board_spot
板块个别实时行情、同花顺行业一览及板块简介、板块异动。适用组合（需填写其参数）：concept_quote/eastmoney/A: board；industry_quote/eastmoney/A: board；industry_overview/ths/A: 无其它参数；industry_profile/ths/A: board；intraday_changes/eastmoney/A: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：concept_quote/industry_quote/industry_overview/industry_profile/intraday_changes
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/ths
- market：string 数据适用市场；可选值：A；默认 'A'
- board：string 板块名称或官方板块代码
- fields：array 可选原始字段；不填返回该数据集默认字段

### board_members_board_members_alt
新浪板块成分股与分类股票列表，及港股通成分股。适用组合（需填写其参数）：sector_constituents/sina/A: board；classified_quotes/sina/A: classification；connect_constituents/eastmoney/HK: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：sector_constituents/classified_quotes/connect_constituents
- source：string 数据来源，歧义时必须指定；可选值：sina/eastmoney
- market：string 数据适用市场；可选值：A/HK
- board：string 板块名称或官方板块代码
- classification：string 该数据集的分类口径；可选值：申万行业/申万二级/热门概念/地域板块
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### quotes_board_series
概念和行业板块日周月历史或分钟行情。适用组合（需填写其参数）：concept_bars/eastmoney/A: board,frequency,start_date,end_date,adjustment；industry_daily/ths/A: board,start_date,end_date；concept_minutes/eastmoney/A: board,frequency；industry_minutes/eastmoney/A: board,frequency
参数（必填标*）：
- kind*：string 业务数据类别；可选值：concept_bars/industry_daily/concept_minutes/industry_minutes
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/ths
- market：string 数据适用市场；可选值：A；默认 'A'
- board*：string 板块名称或官方板块代码
- frequency：string 行情采样频率；可选值：day/week/month/1/5/15/30/60
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- adjustment：string 复权口径；可选值：none/forward/backward
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
