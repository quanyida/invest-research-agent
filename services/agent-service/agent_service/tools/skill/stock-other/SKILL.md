---
name: stock-other
description: 技术选股创新高名单、前期高点及日期；不替代历史行情。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 技术选股创新高名单、前期高点及日期；不替代历史行情。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-other", "script": "technical_breakout", "params": {"symbol": "600519", "window": "创月新高", "fields": ["前期高点"]}}]

## 可执行业务与参数

### technical_breakout
同花顺技术选股创新高名单：前期高点/日期，指定月、半年、一年或历史新高
参数（必填标*）：
- symbol*：string A股代码
- window：string ；可选值：创月新高/半年新高/一年新高/历史新高；默认 '创月新高'
- fields：array 所需指标；不填则提供可用原始字段；可选值：前期高点/前期高点日期/最新价/换手率/涨跌幅

### esg_ratings
秩鼎ESG评级
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD

### esg_ratings_ratings_source
独立ESG评级来源，不合成统一分数。适用组合（需填写其参数）：rating/msci/A: 无其它参数；rating/refinitiv/A: 无其它参数；rating/zhiding/A: 无其它参数
参数（必填标*）：
- kind：string 业务数据类别；可选值：rating；默认 'rating'
- source：string 数据来源，歧义时必须指定；可选值：msci/refinitiv/zhiding
- market：string 数据适用市场；可选值：A；默认 'A'
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### market_attention_attention_ranking
市场关注、综合评分、关注/讨论/交易榜单及热门搜索；非基本面和资金流。适用组合（需填写其参数）：composite_rating/eastmoney/A: 无其它参数；watchlist_count/xueqiu/A: window；discussion_count/xueqiu/A: window；trade_attention/xueqiu/A: window；popularity/eastmoney/A: 无其它参数；rising_popularity/eastmoney/A: 无其它参数；popularity/eastmoney/HK: 无其它参数；search_trending/baidu/global: scope,date,window
参数（必填标*）：
- kind*：string 业务数据类别；可选值：composite_rating/watchlist_count/discussion_count/trade_attention/popularity/rising_popularity/search_trending
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/xueqiu/baidu
- market：string 数据适用市场；可选值：A/HK/global
- window：string 统计区间；不是财报报告期；可选值：weekly_new/popular/today/hour
- scope：string 目标市场或披露范围；可选值：all/A/HK/US
- date：string 原始数据所要求的日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### market_attention_attention_company
个股历史关注度、控盘、排名、关键词及投票、相关证券。适用组合（需填写其参数）：institutional_participation/eastmoney/A: symbol；historical_rating/eastmoney/A: symbol；user_attention/eastmoney/A: symbol；participation_intent/eastmoney/A: symbol；popularity_history/eastmoney/A: symbol；popularity_history/eastmoney/HK: symbol；live_popularity/eastmoney/A: symbol；live_popularity/eastmoney/HK: symbol；keywords/eastmoney/A: symbol；latest_rank/eastmoney/A: symbol；latest_rank/eastmoney/HK: symbol；related_securities/eastmoney/A: symbol；sentiment_vote/baidu/A: symbol,category
参数（必填标*）：
- kind*：string 业务数据类别；可选值：institutional_participation/historical_rating/user_attention/participation_intent/popularity_history/live_popularity/keywords/latest_rank/related_securities/sentiment_vote
- source：string 数据来源，歧义时必须指定；可选值：eastmoney/baidu
- market：string 数据适用市场；可选值：A/HK
- symbol*：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- category：string 业务类别；可选值：index/stock
- fields：array 可选原始字段；不填返回该数据集默认字段

### market_signals_market_movement
盘口异动、涨跌停池、强势和次新股池；日期与事件种类明确。适用组合（需填写其参数）：intraday_movements/eastmoney/A: event；limit_up/eastmoney/A: trade_date；previous_limit_up/eastmoney/A: trade_date；strong_pool/eastmoney/A: trade_date；new_stock_pool/eastmoney/A: trade_date；opened_limit_up/eastmoney/A: trade_date；limit_down/eastmoney/A: trade_date
参数（必填标*）：
- kind*：string 业务数据类别；可选值：intraday_movements/limit_up/previous_limit_up/strong_pool/new_stock_pool/opened_limit_up/limit_down
- source：string 数据来源，歧义时必须指定；可选值：eastmoney；默认 'eastmoney'
- market：string 数据适用市场；可选值：A；默认 'A'
- event：string 事件类别；可选值：火箭发射/快速反弹/大笔买入/封涨停板/打开跌停板/有大买盘/竞价上涨/高开5日线/向上缺口/60日新高/60日大幅上涨/加速下跌/高台跳水/大笔卖出/封跌停板/打开涨停板/有大卖盘/竞价下跌/低开5日线/向下缺口/60日新低/60日大幅下跌
- trade_date：string 交易日期
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

### market_signals_technical_signal
技术选股、突破和量价信号，不作为交易建议或公司基本面。适用组合（需填写其参数）：new_low/ths/A: window；consecutive_up/ths/A: 无其它参数；consecutive_down/ths/A: 无其它参数；volume_growth/ths/A: 无其它参数；volume_shrink/ths/A: 无其它参数；upward_breakout/ths/A: window；downward_breakout/ths/A: window；price_volume_up/ths/A: 无其它参数；price_volume_down/ths/A: 无其它参数；insurance_raising_stakes/ths/A: 无其它参数；chip_distribution/eastmoney/A: symbol,adjustment
参数（必填标*）：
- kind*：string 业务数据类别；可选值：new_low/consecutive_up/consecutive_down/volume_growth/volume_shrink/upward_breakout/downward_breakout/price_volume_up/price_volume_down/insurance_raising_stakes/chip_distribution
- source：string 数据来源，歧义时必须指定；可选值：ths/eastmoney
- market：string 数据适用市场；可选值：A；默认 'A'
- window：string 统计区间；不是财报报告期；可选值：创月新低/半年新低/一年新低/历史新低/5日均线/10日均线/20日均线/30日均线/60日均线/90日均线/250日均线/500日均线
- symbol：string 真实证券代码（A/B股六位、港股五位、美股ticker）
- adjustment：string 复权口径；可选值：none/forward/backward
- filter_symbol：string 仅该市场清单包含明确证券代码时过滤目标证券，非上游参数
- fields：array 可选原始字段；不填返回该数据集默认字段

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
