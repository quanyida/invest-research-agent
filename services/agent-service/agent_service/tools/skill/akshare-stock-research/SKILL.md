---
name: akshare-stock-research
description: >-
  机构研报、评级、盈利预测、分析师指数、目标价、公司公告/新闻、行业分类、重大合同和资讯。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_research.md
---

# 股票数据-研报、预测与资讯

## 能力范围
机构研究报告/评级/预测、分析师、公司新闻与公告线索、目标价、行业分类及市场资讯；研报链接和原始正文是两层。

## 适用场景
例如结合多家机构对某股的未来盈利预期、最新研报或重大公告。只查询原始已披露事实时不把预测当历史实际数。

## 工具发现与使用
有对应目录或研报发现 Tool 直接用；缺预测/评级、新闻时搜索明确相关接口，例如“个股 机构盈利预测”“个股新闻”。需要研报原文时优先既有中台文档工具。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
区分研究主体、机构、报告发布日期、预测期间和数据更新日；目标价及盈利预测须标记机构和成立假设，不同发布日期不能混加。
机构评级、目标价、券商观点、发行人公告和新闻正文各有不同证据权重；预测不等于公司指引或已实现财务数据。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
结构化研报目录/公告链接仅为发现线索。用中台 search_research_reports/search_disclosures 查找，按真实 reference_id download_document；用 grep_document 定位，read_document 读原文；不猜 URL/页码。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-research"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
