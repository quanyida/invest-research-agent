# 股票数据-财务与主营：接口索引（49 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_zyjs_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L6) | 同花顺-主营介绍 | 主营介绍-同花顺；股票代码、主营业务、产品类型、产品名称、经营范围 |
| [`stock_zygc_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L50) | 东方财富网-个股-主营构成 | 主营构成-东财；股票代码、报告日期、分类类型、主营构成、主营收入 |
| [`stock_sy_profile_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L112) | 东方财富网-数据中心-特色数据-商誉-A股商誉市场概况 | A股商誉市场概况；报告期、商誉、商誉减值、净资产、商誉占净资产比例 |
| [`stock_sy_yq_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L174) | 东方财富网-数据中心-特色数据-商誉-商誉减值预期明细 | 商誉减值预期明细；序号、股票代码、股票简称、业绩变动原因、最新商誉报告期 |
| [`stock_sy_jz_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L237) | 东方财富网-数据中心-特色数据-商誉-个股商誉减值明细 | 个股商誉减值明细；序号、股票代码、股票简称、商誉、商誉减值 |
| [`stock_sy_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L297) | 东方财富网-数据中心-特色数据-商誉-个股商誉明细 | 个股商誉明细；序号、股票代码、股票简称、商誉、商誉占净资产比例 |
| [`stock_sy_hy_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L356) | 东方财富网-数据中心-特色数据-商誉-行业商誉 | 行业商誉；行业名称、公司家数、商誉规模、净资产、商誉规模占净资产规模比例 |
| [`stock_calendar_report_baidu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L411) | 百度股市通-财报发行 | 财报发行；股票代码、股票简称、交易所、财报类型、发布时间 |
| [`stock_yjbb_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L470) | 东方财富-数据中心-年报季报-业绩报表 | 业绩报表；序号、股票代码、股票简称、每股收益、营业总收入-营业总收入 |
| [`stock_yjkb_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L535) | 东方财富-数据中心-年报季报-业绩快报 | 业绩快报；序号、股票代码、股票简称、每股收益、营业收入-营业收入 |
| [`stock_yjyg_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L600) | 东方财富-数据中心-年报季报-业绩预告 | 业绩预告；序号、股票代码、股票简称、预测指标、业绩变动 |
| [`stock_yysj_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L660) | 东方财富-数据中心-年报季报-预约披露时间 | 预约披露时间-东方财富；序号、股票代码、股票简称、首次预约时间、一次变更日期 |
| [`stock_report_disclosure`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L718) | 巨潮资讯-数据-预约披露的数据 | 预约披露时间-巨潮资讯；股票代码、股票简称、首次预约、初次变更、二次变更 |
| [`stock_zh_a_disclosure_report_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L775) | 巨潮资讯-首页-公告查询-信息披露公告 | 信息披露公告-巨潮资讯；代码、简称、公告标题、公告时间、公告链接；文档线索需读取原文 |
| [`stock_zh_a_disclosure_relation_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L829) | 巨潮资讯-首页-公告查询-信息披露调研 | 信息披露调研-巨潮资讯；代码、简称、公告标题、公告时间、公告链接；文档线索需读取原文 |
| [`stock_industry_category_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L885) | 巨潮资讯-数据-行业分类数据 | 行业分类数据-巨潮资讯；类目编码、类目名称、终止日期、行业类型、行业类型编码 |
| [`stock_industry_change_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L942) | 巨潮资讯-数据-上市公司行业归属的变动情况 | 上市公司行业归属的变动情况-巨潮资讯；新证券简称、行业中类、行业大类、行业次类、行业门类 |
| [`stock_share_change_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1004) | 巨潮资讯-数据-公司股本变动 | 公司股本变动-巨潮资讯；证券简称、机构名称、境外法人持股、证券投资基金持股、国家持股-受限 |
| [`stock_allotment_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1129) | 巨潮资讯-个股-配股实施方案 | 配股实施方案-巨潮资讯；记录标识、证券简称、停牌起始日、上市公告日期、配股缴款起始日 |
| [`stock_profile_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1227) | 巨潮资讯-个股-公司概况 | 公司概况-巨潮资讯；公司名称、英文名称、曾用简称、A股代码、A股简称 |
| [`stock_ipo_summary_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1291) | 巨潮资讯-个股-上市相关 | 上市相关-巨潮资讯；股票代码、招股公告日期、中签率公告日、每股面值、总发行数量 |
| [`stock_zcfz_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1345) | 东方财富-数据中心-年报季报-业绩快报-资产负债表 | 资产负债表-沪深；序号、股票代码、股票简称、资产-货币资金、资产-应收账款 |
| [`stock_zcfz_bj_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1409) | 东方财富-数据中心-年报季报-业绩快报-资产负债表 | 资产负债表-北交所；序号、股票代码、股票简称、资产-货币资金、资产-应收账款 |
| [`stock_lrb_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1473) | 东方财富-数据中心-年报季报-业绩快报-利润表 | 利润表；序号、股票代码、股票简称、净利润、净利润同比 |
| [`stock_xjll_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1537) | 东方财富-数据中心-年报季报-业绩快报-现金流量表 | 现金流量表；序号、股票代码、股票简称、净现金流-净现金流、净现金流-同比增长 |
| [`stock_financial_report_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1600) | 新浪财经-财务报表-三大报表 | 财务报表-新浪；字段以真实返回和契约为准 |
| [`stock_balance_sheet_by_report_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1661) | 东方财富-股票-财务分析-资产负债表-按报告期 | 资产负债表-按报告期；字段以真实返回和契约为准 |
| [`stock_balance_sheet_by_yearly_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1711) | 东方财富-股票-财务分析-资产负债表-按年度 | 资产负债表-按年度；字段以真实返回和契约为准 |
| [`stock_profit_sheet_by_report_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1775) | 东方财富-股票-财务分析-利润表-报告期 | 利润表-按报告期；字段以真实返回和契约为准 |
| [`stock_profit_sheet_by_yearly_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1825) | 东方财富-股票-财务分析-利润表-按年度 | 利润表-按年度；字段以真实返回和契约为准 |
| [`stock_profit_sheet_by_quarterly_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1889) | 东方财富-股票-财务分析-利润表-按单季度 | 利润表-按单季度；字段以真实返回和契约为准 |
| [`stock_cash_flow_sheet_by_report_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1939) | 东方财富-股票-财务分析-现金流量表-按报告期 | 现金流量表-按报告期；字段以真实返回和契约为准 |
| [`stock_cash_flow_sheet_by_yearly_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L1989) | 东方财富-股票-财务分析-现金流量表-按年度 | 现金流量表-按年度；字段以真实返回和契约为准 |
| [`stock_cash_flow_sheet_by_quarterly_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2048) | 东方财富-股票-财务分析-现金流量表-按单季度 | 现金流量表-按单季度；字段以真实返回和契约为准 |
| [`stock_balance_sheet_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2100) | 同花顺-财务指标-资产负债表 | 资产负债表；report_date、report_name、report_period、quarter_name、metric_name |
| [`stock_profit_sheet_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2160) | 同花顺-财务指标-利润表 | 利润表；report_date、report_name、report_period、quarter_name、metric_name |
| [`stock_cash_flow_sheet_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2220) | 同花顺-财务指标-现金流量表 | 现金流量表；report_date、report_name、report_period、quarter_name、metric_name |
| [`stock_balance_sheet_by_report_delisted_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2282) | 东方财富-股票-财务分析-资产负债表-已退市股票-按报告期 | 资产负债表-按报告期；字段以真实返回和契约为准 |
| [`stock_profit_sheet_by_report_delisted_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2359) | 东方财富-股票-财务分析-利润表-已退市股票-按报告期 | 利润表-按报告期；字段以真实返回和契约为准 |
| [`stock_cash_flow_sheet_by_report_delisted_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2437) | 东方财富-股票-财务分析-现金流量表-已退市股票-按报告期 | 现金流量表-按报告期；字段以真实返回和契约为准 |
| [`stock_financial_hk_report_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2497) | 东方财富-港股-财务报表-三大报表 | 港股财务报表；证券代码、股票代码、股票简称、机构代码、报告期 |
| [`stock_financial_us_report_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2557) | 东方财富-美股-财务分析-三大报表 | 美股财务报表；证券代码、股票代码、股票简称、报告期、报告类型 |
| [`stock_financial_abstract`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2615) | 新浪财经-财务报表-关键指标 | 关键指标-新浪；选项、指标、【具体的报告期】 |
| [`stock_financial_key_indicator_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2666) | 同花顺-财务指标-重要指标 | 关键指标-同花顺；report_date、report_name、report_period、quarter_name、metric_name |
| [`stock_financial_analysis_indicator_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2726) | 东方财富-A股-财务分析-主要指标 | 主要指标-东方财富；SECUCODE、SECURITY_CODE、SECURITY_NAME_ABBR、REPORT_DATE、REPORT_TYPE |
| [`stock_financial_analysis_indicator`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2830) | 新浪财经-财务分析-财务指标 | 财务指标；日期、摊薄每股收益(元)、加权每股收益(元)、每股收益_调整后(元)、扣除非经常性损益后的每股收益(元) |
| [`stock_financial_hk_analysis_indicator_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L2972) | 东方财富-港股-财务分析-主要指标 | 港股财务指标；SECUCODE、SECURITY_CODE、SECURITY_NAME_ABBR、ORG_CODE、REPORT_DATE |
| [`stock_financial_us_analysis_indicator_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L3056) | 东方财富-美股-财务分析-主要指标 | 美股财务指标；SECUCODE、SECURITY_CODE、SECURITY_NAME_ABBR、ORG_CODE、SECURITY_INNER_CODE |
| [`stock_zh_a_gbjg_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_finance.md#L3163) | 东方财富-A股数据-股本结构 | 股本结构；变更日期、总股本、流通受限股份、其他内资持股(受限)、境内法人持股(受限) |
