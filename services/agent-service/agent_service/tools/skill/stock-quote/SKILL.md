---
name: stock-quote
description: 个股行情：历史日线/收盘/开盘、实时行情、五档盘口买卖价格。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 个股行情：历史日线/收盘/开盘、实时行情、五档盘口买卖价格。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-quote", "script": "historical_quote", "params": {"symbol": "600519", "start_date": "20240603", "fields": ["收盘"]}}]

## 可执行业务与参数

### historical_quote
东方财富证券日/周/月历史行情；单日传同一天；收盘字段close或收盘，标识日期自动返回，明确复权
参数（必填标*）：
- symbol*：string 证券代码；美股 ticker 自动解析供应商标识，亦可传已知市场ID.代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- market：string A股/港股/美股；可选值：A/HK/US；默认 'A'
- source：string ；可选值：eastmoney；默认 'eastmoney'
- period：string ；可选值：daily/weekly/monthly；默认 'daily'
- adjust：string 空=不复权、qfq前、hfq后；可选值：/qfq/hfq；默认 ''
- fields：array 所需指标；不填则提供可用原始字段；可选值：开盘/收盘/最高/最低/成交量/成交额/涨跌幅/涨跌额/振幅/换手率/open/close/high/low/volume/amount/change_pct/turnover

### order_book
A股五档盘口的买卖价格或数量，例如卖一价格 side=sell,level=1
参数（必填标*）：
- symbol*：string 证券代码；美股 ticker 自动解析供应商标识，亦可传已知市场ID.代码
- side：string ；可选值：buy/sell；默认 'sell'
- level：integer ；默认 1
- measure：string ；可选值：price/volume；默认 'price'

### current_quote
A/H/美股最新可得行情快照，按证券代码过滤；可能有交易所延迟
参数（必填标*）：
- symbol*：string 证券代码；美股 ticker 自动解析供应商标识，亦可传已知市场ID.代码
- market：string A股/港股/美股；可选值：A/HK/US；默认 'A'
- source：string ；可选值：eastmoney；默认 'eastmoney'
- fields：array 所需指标；不填则提供可用原始字段；可选值：last_price/open/high/low/previous_close/volume/amount/change_pct/最新价/涨跌幅/涨跌额/今开/昨收/成交量/成交额/总市值/流通市值/市盈率-动态/市净率/最高/最低

### search_securities
A股证券代码、名称搜索
参数（必填标*）：
- keyword*：string

### trade_ticks
A股最近可得交易日逐笔成交
参数（必填标*）：
- symbol*：string 证券代码

### market_statistics
交易所市场统计；上交所最新、深交所指定日期
参数（必填标*）：
- exchange*：string ；可选值：SH/SZ
- date：string YYYYMMDD or YYYY-MM-DD

### search_securities_security_universe
交易所证券目录、A+H股和美股代码目录。适用组合（需填写其参数）：exchange_list/sse/SH: category；exchange_list/szse/SZ: category；exchange_list/bse/BJ: 无其它参数；cross_listed/tencent/AH: 无其它参数；exchange_list/sina/US: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：exchange_list/cross_listed
- source：string 数据来源，歧义时必须指定；可选值：sse/szse/bse/tencent/sina
- market：string 数据适用市场；可选值：SH/SZ/BJ/AH/US
- category：string 业务类别；可选值：主板A股/主板B股/科创板/A股列表/B股列表/CDR列表/AB股列表
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### quotes_alternative_bars
股票日周月行情备选来源，按具体市场、时间和复权口径。适用组合（需填写其参数）：bars/sina/A: symbol,frequency,start_date,end_date,adjustment；daily_bars/tencent/A: symbol,start_date,end_date,adjustment；cdr_bars/sina/STAR: symbol,frequency,start_date,end_date；bars/sina/B: symbol,frequency,start_date,end_date,adjustment；bars/sina/STAR: symbol,frequency,adjustment；daily_bars/tencent/AH: symbol,year_from,year_to,adjustment；bars/sina/US: symbol,frequency,adjustment；bars/sina/HK: symbol,frequency,adjustment
参数（必填标*）：
- kind*：string 业务数据类别；可选值：bars/daily_bars/cdr_bars
- source：string 数据来源，歧义时必须指定；可选值：sina/tencent
- market：string 数据适用市场；可选值：A/STAR/B/AH/US/HK
- symbol*：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- frequency：string 行情采样频率；可选值：day/week/month
- start_date：string 查询起始日期
- end_date：string 查询结束日期
- adjustment：string 复权口径；可选值：none/forward/backward/forward_factor/backward_factor
- year_from：string 起始年份
- year_to：string 结束年份
- fields：array 可选原始字段；不填返回该数据集默认字段

### quotes_minute_bars
个股分钟K线、盘前和日内分时；保留来源时间粒度及复权口径。适用组合（需填写其参数）：bars/sina/A: symbol,frequency,adjustment；bars/eastmoney/A: symbol,start_at,end_at,frequency,adjustment；intraday/eastmoney/A: symbol；intraday/sina/A: symbol,trade_date；pre_market/eastmoney/A: symbol,time_from,time_to；bars/sina/B: symbol,frequency,adjustment；bars/eastmoney/US: symbol,start_at,end_at；bars/eastmoney/HK: symbol,frequency,adjustment,start_at,end_at
参数（必填标*）：
- kind*：string 业务数据类别；可选值：bars/intraday/pre_market
- source：string 数据来源，歧义时必须指定；可选值：sina/eastmoney
- market：string 数据适用市场；可选值：A/B/US/HK
- symbol*：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- frequency：string 行情采样频率；可选值：1/5/15/30/60
- adjustment：string 复权口径；可选值：none/forward/backward
- start_at：string 起始日期时间
- end_at：string 结束日期时间
- trade_date：string 交易日期
- time_from：string 起始时间
- time_to：string 结束时间
- fields：array 可选原始字段；不填返回该数据集默认字段

### market_statistics_market_activity
市场开户、地区与行业成交、每日成交、AB股比价、拥挤度与市场宽度。适用组合（需填写其参数）：account_statistics/eastmoney/A: 无其它参数；region_trade/szse/SZ: date；sector_trade/szse/SZ: period,date；daily_trade/sse/SH: trade_date；ab_price_comparison/eastmoney/AB: 无其它参数；congestion/legu/A: 无其它参数；high_low_breadth/legu/A: scope；profitability_breadth/legu/A: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：account_statistics/region_trade/sector_trade/daily_trade/ab_price_comparison/congestion/high_low_breadth/profitability_breadth
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/szse/sse/legu
- market：string 数据适用市场；可选值：A/SZ/SH/AB
- date：string 原始数据所要求的日期
- period：string 统计或报告周期；可选值：当月/当年
- trade_date：string 交易日期
- scope：string 目标市场或披露范围；可选值：all/sse50/csi300/csi500
- fields：array 可选原始字段；不填返回该数据集默认字段

### quotes_market_snapshot
指定交易市场、板块、来源的实时或延时报价列表。适用组合（需填写其参数）：connect_quotes/eastmoney/HK: 无其它参数；listed_quotes/eastmoney/SH: 无其它参数；listed_quotes/eastmoney/SZ: 无其它参数；listed_quotes/eastmoney/BJ: 无其它参数；new_stock_quotes/eastmoney/A: 无其它参数；listed_quotes/eastmoney/CHINEXT: 无其它参数；listed_quotes/eastmoney/STAR: 无其它参数；listed_quotes/sina/A: 无其它参数；listed_quotes/tencent/A: 无其它参数；security_quote/xueqiu/global: symbol；listed_quotes/eastmoney/B: 无其它参数；listed_quotes/sina/B: 无其它参数；listed_quotes/sina/STAR: 无其它参数；cross_listed_comparison/eastmoney/AH: 无其它参数；cross_listed_comparison/tencent/AH: 无其它参数；listed_quotes/sina/US: 无其它参数；pink_sheet_quotes/eastmoney/US: 无其它参数；famous_quotes/eastmoney/US: category；main_board_quotes/eastmoney/HK: 无其它参数；listed_quotes/sina/HK: 无其它参数；famous_quotes/eastmoney/HK: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：connect_quotes/listed_quotes/new_stock_quotes/security_quote/cross_listed_comparison/pink_sheet_quotes/famous_quotes/main_board_quotes
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/sina/tencent/xueqiu
- market：string 数据适用市场；可选值：HK/SH/SZ/BJ/A/CHINEXT/STAR/global/B/AH/US
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- category：string 业务类别；可选值：科技类/金融类/医药食品类/媒体类/汽车能源类/制造零售类
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
