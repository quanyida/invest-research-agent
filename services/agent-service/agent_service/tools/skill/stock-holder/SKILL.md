---
name: stock-holder
description: 股东户数、十大股东统计和持股变化（不是港股通个股持股）。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 股东户数、十大股东统计和持股变化（不是港股通个股持股）。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-holder", "script": "shareholder_count", "params": {"symbol": "600519", "date": "20240930"}}]

## 可执行业务与参数

### shareholder_count
查询指定日期股东户数及变化
参数（必填标*）：
- symbol*：string A股代码
- date*：string YYYYMMDD or YYYY-MM-DD

### holder_statistics
指定报告期十大股东持股统计，不混同沪深港通个股持股
参数（必填标*）：
- date*：string YYYYMMDD or YYYY-MM-DD
- holder：string 股东名称，可选

### top_holders
指定期十大股东或十大流通股东
参数（必填标*）：
- symbol*：string 证券代码
- date*：string YYYYMMDD or YYYY-MM-DD
- kind：string ；可选值：all/free_float；默认 'all'

### ownership_events
股权质押公告或限售解禁
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date*：string YYYYMMDD or YYYY-MM-DD
- kind*：string ；可选值：pledge/unlock

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
