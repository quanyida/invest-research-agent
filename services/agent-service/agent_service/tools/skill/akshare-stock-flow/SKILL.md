---
name: akshare-stock-flow
description: >-
  查询个股、行业、概念资金流，沪深港通资金和持股、龙虎榜、大宗交易、筹码及融资融券；用于特定交易日资金方向、交易活跃度及历史资金流研究。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_flow.md
---

# 股票数据-资金与交易

## 能力范围
资金流实时/历史/排行、沪深港通、结算汇率、龙虎榜、大宗交易、筹码、融资融券。

## 适用场景
例如某个股指定交易日主力净流入或行业过去一周资金流；查看龙虎榜不是证明某类投资者买入。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
先确认行情和资金流不是同一指标；已有满足市场及时间的资金流 Tool 直接用。缺口搜索“个股 历史 主力净流入”“融资融券 沪市 余额”或“龙虎榜 机构买卖 明细”。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
核实证券市场及交易日，实时、历史和排行窗口不同；今日未收盘快照不能当日完整资金流。
流入、流出及净额区分；大单/主力分类是供应商统计口径，不等于真实机构资金或持仓变动。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
单位为元、万元、亿元或比例等，以列头/官方说明为准。净额累加同范围，避免跨接口重复。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-flow"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
