---
name: akshare-stock-financial
description: >-
  查询利润表、资产负债表、现金流量表、财务指标、主营构成/分产品分地区、业绩快报预告与报告期以及披露信息；适用于三表、营收净利润、现金流、盈利能力、企业经营分析。
license: MIT
compatibility: AgentScope 2.0.12; requires the enabled investment data platform and official AKShare discovery; read-only.
metadata:
  author: invest-research-agent
  version: "1.0.0"
  official-category: stock_finance.md
---

# 股票数据-财务与主营

## 能力范围
利润表、资产负债表、现金流量表和财务指标；主营构成、财务报告披露、业绩预告与快报、商誉等。也有港美股财务报表。

## 适用场景
例如近三年营业收入、归母净利润、经营现金流与财报同比，先确定主体、年份/季度、是否累计及合并口径。 一个任务可以并行或依次使用多个相关 Skill；无需激活无关领域。

## 工具发现与使用
以下描述的是数据需求语义；实际发现时优先使用已核对的准确接口名。
已有对应报表就直接查，不为每个列名发现一套工具。缺报表分别搜索“个股 按报告期 利润表”“现金流量表 经营活动现金流”或“主营构成 分产品”；若一次搜索需要多个独立需求，逐项明确。
激活本 Skill 不注册任何接口。当前工具不能覆盖数据需求时才调用 `discover_financial_tools`，输入具体指标、主体市场、期间和必要的返回字段；已知与主体/市场、期间、目标字段匹配的准确接口名时，直接用名称发现；不知道准确接口名、存在多个独立指标或首次结果不适用时，先调用 `read_financial_skill_reference` 读取本 Skill 的 `interface-index.md`，依据返回字段与参数口径选出最适合的准确接口名，再传给 `discover_financial_tools`。多项独立需求请列出各自准确接口名（逗号分隔），不要把公司名、长篇问题、同义词拼成宽泛检索。不得检索整个分类、臆造接口/参数或重复发现已注册且适用的接口。注册成功后下一轮按实际 Schema 直接调用；工具失败、错主体/错期间或缺字段时明确缺口再找替代。

## 数据查询规范
确定证券标识、市场和公司；报告期、披露时间、数据报告日期应独立核对，不能用最新财年填旧财年。
报告期累计利润表/现金流量表和单季不同；要从累计值求单季差分时使用可比期、同单位原子事实与 calculate_evidence；不凭估计。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
资产负债表为时点余额；合并与母公司不可混用。收入、营业利润、净利润、归母和扣非各自独立。
保留实际返回证据 ID、来源、时间、主体、单位与口径，区分空结果、失败及未查证；原始证据与推导分开，证据不足不得虚构。

## 参考资料
需确认接口名、返回字段或参数时读接口索引；仅需领域口径时读 data-guide.md。具体用法：用 `read_financial_skill_reference`，skill="akshare-stock-financial"，reference="interface-index.md" 或 "data-guide.md"。只在当前问题需要时读取，参考不是工具注册也不是研究证据。
