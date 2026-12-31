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
- direction*：string ；可选值：南向持股/北向持股/沪股通持股/深股通持股
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array 所需指标；不填则提供可用原始字段；可选值：当日收盘价/当日涨跌幅/持股数量/持股市值/持股数量占发行股百分比

### connect_flow
沪深港通历史成交净买额和资金流向（方向严格区分）
参数（必填标*）：
- direction*：string ；可选值：北向资金/沪股通/深股通/南向资金/港股通沪/港股通深
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array 所需指标；不填则提供可用原始字段；可选值：当日成交净买额/买入成交额/卖出成交额/当日资金流入/当日余额/历史累计净买额/持股市值

### exchange_rate
深交所深港通港股通参考汇率，指定适用日及买/卖方向
参数（必填标*）：
- date*：string YYYYMMDD or YYYY-MM-DD
- side：string ；可选值：buy/sell；默认 'buy'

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

### trade_events
个股龙虎榜或大宗交易
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD
- kind*：string ；可选值：dragon_tiger/block_trade

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
