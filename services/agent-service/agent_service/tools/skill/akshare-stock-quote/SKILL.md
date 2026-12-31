---
name: akshare-stock-quote
description: >-
  A/H/美股个股实时、历史、不复权及分钟行情、成交、五档盘口、市场统计、涨跌停、公司基本信息。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_quote.md
---

# 股票数据-行情数据

## 能力范围
个股/市场实时和历史行情、盘口、分钟及逐笔、涨跌停池及交易所统计；官方此页也含公司基本信息、AH 比较等。

## 适用场景
例如指定贵州茅台某交易日收盘、近一月价格走势、港美股历史行情，先确定市场、日期和复权口径。不是把最新报价当历史日期数据。

## 工具发现与使用
先看当前是否已有符合市场和频率的行情 Tool；缺历史日线可搜索“A股 历史日线 收盘价”，缺盘口才搜索“个股实时盘口”。日线和分钟不能互换。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
代码和市场先核实，A股六位、港股五位、美股代码等只是常见格式，实际 symbol 以工具 Schema 为准；不要默认加市场前缀。
历史区间核对 start/end 日期、交易日与时区。指定单个交易日且接口支持单日区间时，起止日期都用该日；无须自行扩大到相邻日期。盘中快照不等于当日收盘；停牌或休市没有行情不能记作零。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
复权价格与不复权收盘分开；价格涨跌与总回报不等价。按实际起止值及交易日计算收益。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-quote"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
