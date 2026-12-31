---
name: akshare-stock-holder
description: >-
  十大股东及流通股东、股东户数、持股变动、机构基金持仓、机构调研、股权质押。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_holder.md
---

# 股票数据-股东与机构

## 能力范围
股东名册及流通股东、股东户数、机构/基金持仓、调研统计、质押与高管持股变化。

## 适用场景
例如最近几个报告期基金持股比例、机构持仓增减或股东户数；不要把机构调研等同于真实持仓。

## 工具发现与使用
检查已有股东或机构工具能否覆盖所需具体名册/统计；缺十大股东则精确搜索“十大股东 报告期”，缺基金持仓搜索“基金持仓明细 报告期”。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
股东名册、十大流通股东和基金持仓是不同表，持股数量/比例的分母不同；同一股东名规范化时保留原始名称。
报告截止日与公告/披露日分开，只有披露后能使用的数据才可做当时判断；缺本期不能以前期冒充。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
持股股数、占总股本比例、占流通股比例与市值不可混用，注意万股/股、比例百分数。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-holder"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
