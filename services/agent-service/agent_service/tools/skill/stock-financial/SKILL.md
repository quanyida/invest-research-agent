---
name: stock-financial
description: 指定报告期利润表、资产负债表、现金流量表、个股历史财报、商誉及预约披露。
license: MIT
compatibility: AgentScope 2.0.12; governed investment-data MCP
metadata:
  author: invest-research-agent
  version: 1.0.0
---

# 指定报告期利润表、资产负债表、现金流量表、个股历史财报、商誉及预约披露。

先读取本 Skill，再通过 run_financial_skill 的 requests 数组调用业务 Script；多项独立需求可合并一批，跨 Skill 先分别激活。不得猜测底层接口或执行任意脚本。

示例 requests（仅说明格式，不是固定用户数据；请求项可选 offset、limit、refresh）：
[{"skill": "stock-financial", "script": "period_statement", "params": {"symbol": "600519", "date": "20240331", "statement": "income", "fields": ["净利润"]}}]

## 可执行业务与参数

### period_statement
东方财富指定报告期全市场报表，按股票代码找原行；用于季度利润、货币资金和现金流，不能混个股历年报表
参数（必填标*）：
- symbol*：string A股六位代码
- date*：string 报告期末日期
- statement*：string 利润表/资产负债表/现金流量表；可选值：income/balance/cash_flow
- market：string ；可选值：沪深A股/京市A股；默认 '沪深A股'
- fields：array 所需指标；不填则提供可用原始字段；可选值：货币资金/总资产/经营活动现金流量净额/总负债/序号/股票代码/股票简称/净利润/净利润同比/营业总收入/营业总收入同比/营业总支出-营业支出/营业总支出-销售费用/营业总支出-管理费用/营业总支出-财务费用/营业总支出-营业总支出/营业利润/利润总额/公告日期/资产-货币资金/资产-应收账款/资产-存货/资产-总资产/资产-总资产同比/负债-应付账款/负债-总负债/负债-预收账款/负债-总负债同比/资产负债率/股东权益合计/净现金流-净现金流/净现金流-同比增长/经营性现金流-现金流量净额/经营性现金流-净现金流占比/投资性现金流-现金流量净额/投资性现金流-净现金流占比/融资性现金流-现金流量净额/融资性现金流-净现金流占比/total_operating_revenue/operating_revenue/net_profit_parent/net_profit/total_assets/total_liabilities/cash/operating_cash_flow/investing_cash_flow/financing_cash_flow

### company_statement
个股财务三表，A/H/US按明确报告口径查询原表；不替代全市场业绩表
参数（必填标*）：
- symbol*：string 证券代码
- statement*：string 利润表/资产负债表/现金流量表；可选值：income/balance/cash_flow
- start_date：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- market：string ；可选值：A/HK/US；默认 'A'
- period_basis：string ；可选值：reported/annual/single_quarter/cumulative；默认 'reported'
- report_scope：string 来源未证明合并或母公司口径时拒绝；可选值：as_reported/consolidated/parent；默认 'as_reported'
- metric_name：string 港美股长表原始项目名称
- fields：array

### goodwill
个股商誉减值明细（商誉金额不是商誉减值）
参数（必填标*）：
- symbol*：string A股六位代码
- date*：string 报告期末
- fields：array 所需指标；不填则提供可用原始字段；可选值：商誉/商誉减值/商誉占净资产比例/商誉减值占净资产比例/净利润/商誉减值占净利润比例

### disclosure_schedule
东方财富年报季报预约披露时间，首次预约/变更/实际披露日分别保留
参数（必填标*）：
- symbol*：string A股六位代码
- date*：string 报告期末
- market：string ；可选值：沪深A股/沪市A股/科创板/深市A股/创业板/京市A股/ST板；默认 '沪深A股'

### company_profile
A股或港股公司概况
参数（必填标*）：
- symbol*：string 证券代码
- market：string ；可选值：A/HK；默认 'A'

### business_segments
主营构成及报告期数据
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- classification：string
- fields：array

### financial_indicators
指定报告期主要财务指标
参数（必填标*）：
- symbol*：string 证券代码
- start_date*：string YYYYMMDD or YYYY-MM-DD
- end_date：string YYYYMMDD or YYYY-MM-DD
- fields：array
- period_basis：string ；可选值：reported/annual/single_quarter；默认 'reported'

### earnings_updates
公司业绩预告或快报，不能当作正式财报
参数（必填标*）：
- symbol*：string 证券代码
- date*：string YYYYMMDD or YYYY-MM-DD
- kind*：string ；可选值：forecast/flash

## 结果规则
- records 中 values 是原始字段，labels 为定位标签，citation/evidence_id 为本轮真实证据。每项数值立即引用对应编号，先写数值和单位及对应引用，再写分号、括号解释或下一事实。Markdown 表格也在数值所在单元格内紧接真实引用，不另设引用列或将引用放到解释之后。
- scope=unverified 或 partial/insufficient 只能如实报告查询原值及未核实部分；null 非零，查询失败不是无结果。有明确日期/主体冲突的记录不代替目标。
- complete=false 表示未遍历全部源结果，display_truncated 仅为展示裁剪；不基于预览计算总体排名或均值。同一Run相同业务接口、请求与分页复用首次有效非空证据；不同日期或字段投影由中台共享原始查询缓存，不冒充新的实时读数，用户明确刷新用请求项 refresh=true；复用不是独立验证。明确只问指定表/source原值时不反复查同一数据，疑点如实另列。脚本已指定数据口径，不混用不同来源；口径不足才按需补查其他业务或金融原文。
