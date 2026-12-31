---
name: akshare-stock-other
description: >-
  技术选股（创新高低、连续涨跌、放量缩量、均线突破）及 ESG 评级；不是通用兜底组。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_other.md
---

# 股票数据-其他

## 能力范围
技术选股排行与信号、ESG 评级与不同数据提供方；官方未列能力不凭该组名称猜测。

## 适用场景
例如查询创新高个股清单、持续放量或指定机构 ESG 评级。不要为了问候、通用分析激活本 Skill。

## 工具发现与使用
先检查是否有对应选股条件或评级工具；若无，搜索“技术选股 创新高”“ESG 评级 机构”之类明确需求，而非“股票其他”。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
明确市场及筛选规则：创新高/低、连续上涨、放量和缩量各自独立；当前清单不能冒充历史截面。
技术选股信号为筛选条件，非收益保证；注明统计日期、样本范围及窗口，不在没有完整数据时声称全市场排名。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
均线突破、量价指标定义以官方或原始字段口径为准，不根据接口名自行解释周期/阈值。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-other"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
