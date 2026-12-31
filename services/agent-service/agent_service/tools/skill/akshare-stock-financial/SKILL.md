---
name: akshare-stock-financial
description: >-
  利润表、资产负债表、现金流量表、财务指标、主营分产品/地区、业绩预告快报、报告期、披露时间及商誉。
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
例如近三年营业收入、归母净利润、经营现金流与财报同比，先确定主体、年份/季度、是否累计及合并口径。

## 工具发现与使用
已有对应报表就直接查，不为每个列名发现一套工具。缺报表分别搜索“个股 按报告期 利润表”“现金流量表 经营活动现金流”或“主营构成 分产品”；若一次搜索需要多个独立需求，逐项明确。
缺接口时用 discover_financial_tools 提交明确需求；已知准确接口名直接发现，歧义时按需查接口索引。不得将领域目录视为执行授权。

## 数据查询规范
确定证券标识、市场和公司；报告期、披露时间、数据报告日期应独立核对，不能用最新财年填旧财年。
报告期累计利润表/现金流量表和单季不同；要从累计值求单季差分时使用可比期、同单位原子事实与 calculate_evidence；不凭估计。
独立工具仍不适用、需要翻页或刷新时，可用现有 `reset_tools` 显式开启兼容中台取数，按真实 Schema 操作；不能把截断页视作全量。

## 数据质量与证据要求
资产负债表为时点余额；合并与母公司不可混用。收入、营业利润、净利润、归母和扣非各自独立。
证据遵循系统统一规则。

## 参考资料
read_financial_skill_reference：skill="akshare-stock-financial"，reference="interface-index.md"，query=具体数据需求（默认少量候选，可翻页或跨组）；领域口径用 data-guide.md。无需读取整个索引。
