---
name: akshare-stock-board
description: >-
  查询行业及概念板块目录、成分、历史/分钟行情、板块异动与股票热度、千股千评、互动问答；适用于行业轮动、板块成分变动、关注排名和板块对比。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_board.md
---

# 股票数据-板块与热度

## 能力范围
行业/概念板块名称、成分、实时历史走势与排行、热度/关注/舆情互动、板块异动。

## 适用场景
例如半导体板块本周表现与成分股、行业轮动或者某股关注指数；热度不是事实收益预测。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
先核对板块来源与分类（如同花顺、东方财富），当前工具足够直接用。缺口搜索“东方财富 行业板块 成分”“概念板块 历史行情”“个股热度排名”。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
板块名称、代码、分类层级和供应商需一致；同名板块、行业与概念不等同，不把成分数直接相加。
区分历史日线、分钟、最新排行以及成分股快照；成分会变化，现时列表不能冒充历史集合。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
板块指数涨跌、成交量、成交额和个股收益不同；排名口径、统计窗口与单位明确。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-board"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
