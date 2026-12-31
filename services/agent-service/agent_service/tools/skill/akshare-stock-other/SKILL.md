---
name: akshare-stock-other
description: >-
  查询 AKShare 官方其他股票数据中的技术选股条件（创新高低、连续涨跌、放量缩量、均线突破等）与 ESG 评级；仅在用户明确要求这些数据时激活，非所有缺口的兜底类别。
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
例如查询创新高个股清单、持续放量或指定机构 ESG 评级。不要为了问候、通用分析激活本 Skill。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
先检查是否有对应选股条件或评级工具；若无，搜索“技术选股 创新高”“ESG 评级 机构”之类明确需求，而非“股票其他”。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
明确市场及筛选规则：创新高/低、连续上涨、放量和缩量各自独立；当前清单不能冒充历史截面。
技术选股信号为筛选条件，非收益保证；注明统计日期、样本范围及窗口，不在没有完整数据时声称全市场排名。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
均线突破、量价指标定义以官方或原始字段口径为准，不根据接口名自行解释周期/阈值。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-other"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
