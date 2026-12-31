---
name: akshare-stock-valuation
description: >-
  查询个股、指数与市场 PE/PB/PS、市值、股息率及历史估值、股债利差等市场价值指标；适合指定日期估值、历史估值分位与跨标的估值对比。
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
例如贵州茅台当前 PE(TTM) 或近三年历史 PE/PB，要求日期与具体口径；行情页的比较接口可补充但不得用旧快照冒充当前值。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
已有正确时点/口径的估值 Tool 直接用。缺失时搜索“个股 历史估值 市盈率 TTM”“A股 股息率”“指数 市净率”等；不需要为了估值调用整组接口。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
核对证券、市场、估值日期，个股估值与指数/全市场统计不同；不同交易所币种或交易日不同。
PE 静态（上年利润）、动态/预测、TTM 分开，亏损导致负值不能按正常正估值倍数解释；PB、PS 指标含义不同。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
总市值与流通市值不同，使用实际币种和股本；若市值来自某历史报价日，不能称当前市值。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-valuation"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
