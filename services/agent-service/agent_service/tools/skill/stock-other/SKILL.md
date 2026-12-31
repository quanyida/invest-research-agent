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

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
