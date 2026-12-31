---
name: akshare-stock-issuance
description: >-
  查询新股发行、IPO 审核与注册、上市退市、股票基础代码、停复牌、配股增发回购、限售解禁及分红派息；适用于发行事件、公司状态和分红计划/实施核实。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_issue.md
---

# 股票数据-发行、上市与分红

## 能力范围
发行审核、上市/退市、分红派息、新股申购及收益、配股增发、限售股解禁、回购、公司事件日历。

## 适用场景
例如核验某公司现金分红方案和实施日、未来解禁安排、IPO 审核阶段或上市状态。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
先直接使用已注册的发行或分红工具；缺口按“分红派息 实施公告 登记日”“限售解禁 明细”“IPO 注册状态”等精确发现。不要把发行公告当实际完成。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
确认公司和市场，发行/申购、上市、审核注册和退市各有独立事件及状态；代码变更与原代码要保留映射。
分红预案、股东大会通过、实施公告、除权除息、股权登记日、派息日不能混为同一日期。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
每股、每10股、税前税后、送转股与现金分红的单位须核对；分红计划不等同已实际支付。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-issuance"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
