---
name: akshare-stock-research
description: >-
  查询机构研报、评级及盈利预测、分析师、目标价、公司公告/新闻与资讯、行业分类和重大合同/股东变动资讯；适用于研报观点交叉分析、未来预期及现有披露核验。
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
例如结合多家机构对某股的未来盈利预期、最新研报或重大公告。只查询原始已披露事实时不把预测当历史实际数。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
有对应目录或研报发现 Tool 直接用；缺预测/评级、新闻时搜索明确相关接口，例如“个股 机构盈利预测”“个股新闻”。需要研报原文时优先既有中台文档工具。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
区分研究主体、机构、报告发布日期、预测期间和数据更新日；目标价及盈利预测须标记机构和成立假设，不同发布日期不能混加。
机构评级、目标价、券商观点、发行人公告和新闻正文各有不同证据权重；预测不等于公司指引或已实现财务数据。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
结构化研报目录/公告链接仅为发现线索。用中台 search_research_reports/search_disclosures 查找，按真实 reference_id download_document；用 grep_document 定位，read_document 读原文；不猜 URL/页码。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-research"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
