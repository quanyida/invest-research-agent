---
name: akshare-stock-flow
description: >-
  个股/行业/概念资金流、沪深港通持股和汇率、龙虎榜、大宗交易、筹码、融资融券，含历史交易日。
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
例如某个股指定交易日主力净流入或行业过去一周资金流；查看龙虎榜不是证明某类投资者买入。

## 工具发现与使用
先确认行情和资金流不是同一指标；已有满足市场及时间的资金流 Tool 直接用。缺口搜索“个股 历史 主力净流入”“融资融券 沪市 余额”或“龙虎榜 机构买卖 明细”。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
核实证券市场及交易日，实时、历史和排行窗口不同；今日未收盘快照不能当日完整资金流。
流入、流出及净额区分；大单/主力分类是供应商统计口径，不等于真实机构资金或持仓变动。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
单位为元、万元、亿元或比例等，以列头/官方说明为准。净额累加同范围，避免跨接口重复。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-flow"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
