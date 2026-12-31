---
name: akshare-stock-issuance
description: >-
  新股申购发行及打新收益、IPO审核注册、上市退市、股票代码、停复牌、配股增发回购、限售解禁、分红派息。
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
例如核验某公司现金分红方案和实施日、未来解禁安排、IPO 审核阶段或上市状态。

## 工具发现与使用
先直接使用已注册的发行或分红工具；缺口按“分红派息 实施公告 登记日”“限售解禁 明细”“IPO 注册状态”等精确发现。不要把发行公告当实际完成。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
确认公司和市场，发行/申购、上市、审核注册和退市各有独立事件及状态；代码变更与原代码要保留映射。
分红预案、股东大会通过、实施公告、除权除息、股权登记日、派息日不能混为同一日期。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
每股、每10股、税前税后、送转股与现金分红的单位须核对；分红计划不等同已实际支付。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-issuance"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
