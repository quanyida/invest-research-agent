---
name: akshare-stock-quote
description: >-
  查询 A 股、港股、美股个股实时及历史行情、分钟分时、成交与盘口、市场统计和涨跌停异动；适用于指定期间收盘价、收益率、成交量及市场复盘。仅在研究需要行情或该页的比较指标时激活。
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
例如指定贵州茅台某交易日收盘、近一月价格走势、港美股历史行情，先确定市场、日期和复权口径。不是把最新报价当历史日期数据。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
先看当前是否已有符合市场和频率的行情 Tool；缺历史日线可搜索“A股 历史日线 收盘价”，缺盘口才搜索“个股实时盘口”。日线和分钟不能互换。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
代码和市场先核实，A股六位、港股五位、美股代码等只是常见格式，实际 symbol 以工具 Schema 为准；不要默认加市场前缀。
历史区间核对 start/end 日期、交易日与时区。盘中快照不等于当日收盘；停牌或休市没有行情不能记作零。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
复权价格与不复权收盘分开；价格涨跌与总回报不等价。按实际起止值及交易日计算收益。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-quote"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
