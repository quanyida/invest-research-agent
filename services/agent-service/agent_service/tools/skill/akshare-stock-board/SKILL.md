---
name: akshare-stock-board
description: >-
  行业/概念板块目录、成分、实时历史及分钟行情、异动、热度排行、千股千评、互动问答。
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
例如半导体板块本周表现与成分股、行业轮动或者某股关注指数；热度不是事实收益预测。

## 工具发现与使用
先核对板块来源与分类（如同花顺、东方财富），当前工具足够直接用。缺口搜索“东方财富 行业板块 成分”“概念板块 历史行情”“个股热度排名”。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
板块名称、代码、分类层级和供应商需一致；同名板块、行业与概念不等同，不把成分数直接相加。
区分历史日线、分钟、最新排行以及成分股快照；成分会变化，现时列表不能冒充历史集合。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
板块指数涨跌、成交量、成交额和个股收益不同；排名口径、统计窗口与单位明确。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-board"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
