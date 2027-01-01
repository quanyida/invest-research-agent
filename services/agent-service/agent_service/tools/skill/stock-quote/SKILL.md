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

### market_statistics
交易所市场统计；上交所最新、深交所指定日期
参数（必填标*）：
- exchange*：string ；可选值：SH/SZ
- date：string YYYYMMDD or YYYY-MM-DD

### historical_quote
证券历史行情：同一套参数跨东方财富、新浪、腾讯。source缺省由市场和证券类型选择；指定来源不替换。频率day/week/month，adjustment=none/forward/backward；factor仅支持有因子序列的来源，不能当作OHLC。日期范围统一在中台校验和过滤。各来源原始数值及计量单位保留。
参数（必填标*）：
- symbol*：string 证券代码
- market：string ；可选值：A/HK/US/STAR/B/AH；默认 'A'
- source：string ；可选值：auto/eastmoney/sina/tencent；默认 'auto'
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- frequency：string ；可选值：day/week/month；默认 'day'
- adjustment：string ；可选值：none/forward/backward/forward_factor/backward_factor；默认 'none'
- instrument：string ；可选值：stock/cdr；默认 'stock'
- fields：array 优先 open/high/low/close/volume/amount/turnover；保留原始值和单位，不混合复权或成交量口径

### minute_bars
证券分钟K线：统一起止交易所当地时间、frequency=1/5/15/30/60与adjustment；源支持不同，不支持时拒绝。东方财富1分钟不复权，美国东方财富仅1分钟。新浪为近期数据，不支持远期历史保证，返回后严格按时间过滤。逐笔成交另用get_trade_ticks。
参数（必填标*）：
- symbol*：string 证券代码（美股ticker自动解析）
- market：string ；可选值：A/B/HK/US；默认 'A'
- source：string ；可选值：auto/eastmoney/sina；默认 'auto'
- start_at*：string 交易所当地时间 YYYY-MM-DD HH:MM:SS
- end_at*：string 交易所当地时间 YYYY-MM-DD HH:MM:SS
- frequency：string ；可选值：1/5/15/30/60；默认 '1'
- adjustment：string ；可选值：none/forward/backward；默认 'none'
- fields：array 优先 open/high/low/close/volume/amount/turnover；保留原始值和单位，不混合复权或成交量口径

### premarket_bars
A股最新可用交易日盘前分时，使用时刻范围，不能指定历史日期。
参数（必填标*）：
- symbol*：string A股代码
- time_from*：string 最新交易日时刻 HH:MM:SS
- time_to*：string 最新交易日时刻 HH:MM:SS
- fields：array 优先 open/high/low/close/volume/amount/turnover；保留原始值和单位，不混合复权或成交量口径

### trade_ticks
A股逐笔/分时成交记录，非分钟K线。指定trade_date默认新浪；不指定日期默认腾讯最近交易日，也可明确东方财富最近交易日。保留各来源的成交时间、价格、手数/股数及方向原始口径。
参数（必填标*）：
- symbol*：string A股代码
- trade_date：string YYYYMMDD or YYYY-MM-DD
- source：string ；可选值：auto/sina/tencent/eastmoney；默认 'auto'
- fields：array 可选原始字段；不填返回该数据集默认字段

### search_securities_security_universe
交易所证券目录、A+H股和美股代码目录。适用组合（需填写其参数）：exchange_list/sse/SH: category；exchange_list/szse/SZ: category；exchange_list/bse/BJ: 无其它参数；cross_listed/tencent/AH: 无其它参数；exchange_list/sina/US: 无其它参数
参数（必填标*）：
- kind*：string 业务数据类别；可选值：exchange_list/cross_listed
- source：string 数据来源，歧义时必须指定；可选值：sse/szse/bse/tencent/sina
- market：string 数据适用市场；可选值：SH/SZ/BJ/AH/US
- category：string 业务类别；可选值：主板A股/主板B股/科创板/A股列表/B股列表/CDR列表/AB股列表
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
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
