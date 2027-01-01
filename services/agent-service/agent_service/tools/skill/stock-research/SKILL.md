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

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
