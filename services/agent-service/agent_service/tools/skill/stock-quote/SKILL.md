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
指定证券日/周/月历史行情；单日只传同一天；明确复权
参数（必填标*）：
- symbol*：string 证券代码；美股 ticker 自动解析供应商标识，亦可传已知市场ID.代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- market：string A股/港股/美股；可选值：A/HK/US；默认 'A'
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

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
