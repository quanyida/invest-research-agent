---
name: akshare-stock-holder
description: >-
  查询十大股东、十大流通股东、股东户数、持股变动、机构基金持仓、机构调研和股权质押；用于报告期股东结构、筹码和机构变化分析。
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
例如最近几个报告期基金持股比例、机构持仓增减或股东户数；不要把机构调研等同于真实持仓。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
检查已有股东或机构工具能否覆盖所需具体名册/统计；缺十大股东则精确搜索“十大股东 报告期”，缺基金持仓搜索“基金持仓明细 报告期”。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
股东名册、十大流通股东和基金持仓是不同表，持股数量/比例的分母不同；同一股东名规范化时保留原始名称。
报告截止日与公告/披露日分开，只有披露后能使用的数据才可做当时判断；缺本期不能以前期冒充。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
持股股数、占总股本比例、占流通股比例与市值不可混用，注意万股/股、比例百分数。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-holder"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
