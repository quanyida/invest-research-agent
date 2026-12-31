---
name: akshare-stock-valuation
description: >-
  个股/指数/市场 PE、PB、PS、市值、股息率、历史估值、股债利差与市场价值指标。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_valuation.md
---

# 股票数据-估值与市场指标

## 能力范围
个股、指数及市场估值序列、A/H/美股估值数据、股息率、市场活动及股债利差；具体 PS/总市值等以实际接口字段为准。

## 适用场景
例如贵州茅台当前 PE(TTM) 或近三年历史 PE/PB，要求日期与具体口径；行情页的比较接口可补充但不得用旧快照冒充当前值。

## 工具发现与使用
已有正确时点/口径的估值 Tool 直接用。缺失时搜索“个股 历史估值 市盈率 TTM”“A股 股息率”“指数 市净率”等；不需要为了估值调用整组接口。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
核对证券、市场、估值日期，个股估值与指数/全市场统计不同；不同交易所币种或交易日不同。
PE 静态（上年利润）、动态/预测、TTM 分开，亏损导致负值不能按正常正估值倍数解释；PB、PS 指标含义不同。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
总市值与流通市值不同，使用实际币种和股本；若市值来自某历史报价日，不能称当前市值。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-valuation"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
