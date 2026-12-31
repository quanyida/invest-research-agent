# 股票数据-股东与机构：接口索引（36 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_jgdy_tj_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L8) | 东方财富网-数据中心-特色数据-机构调研-机构调研统计 | 机构调研-统计；序号、代码、最新价、涨跌幅、接待机构数量 |
| [`stock_jgdy_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L68) | 东方财富网-数据中心-特色数据-机构调研-机构调研详细 | 机构调研-详细；序号、代码、最新价、涨跌幅、调研机构 |
| [`stock_gpzy_profile_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L133) | 东方财富网-数据中心-特色数据-股权质押-股权质押市场概况 | 股权质押市场概况；交易日期、A股质押总比例、质押公司数量、质押笔数、质押总股数 |
| [`stock_gpzy_pledge_ratio_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L190) | 东方财富网-数据中心-特色数据-股权质押-上市公司质押比例 | 上市公司质押比例；序号、股票代码、股票简称、交易日期、所属行业 |
| [`stock_gpzy_pledge_ratio_chinaclear`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L252) | 中国证券登记结算有限责任公司-股票质押信息-股票质押比例；中登按周公布，每个自然周只提供最后一个交易日的数据 | 股票质押比例-中国结算；序号、统计日期、股票代码、股票简称、质押笔数 |
| [`stock_gpzy_pledge_ratio_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L305) | 东方财富网-数据中心-特色数据-股权质押-重要股东股权质押明细 | 重要股东股权质押明细；序号、股票代码、股票简称、股东名称、质押股份数量 |
| [`stock_gpzy_individual_pledge_ratio_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L370) | 东方财富网-数据中心-股权质押-个股 | 个股重要股东股权质押明细；序号、股票代码、股票简称、股东名称、质押股份数量 |
| [`stock_gpzy_distribute_statistics_company_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L447) | 东方财富网-数据中心-特色数据-股权质押-质押机构分布统计-证券公司 | 质押机构分布统计-证券公司；序号、质押机构、质押公司数量、质押笔数、质押数量 |
| [`stock_gpzy_distribute_statistics_bank_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L533) | 东方财富网-数据中心-特色数据-股权质押-质押机构分布统计-银行 | 质押机构分布统计-银行；序号、质押机构、质押公司数量、质押笔数、质押数量 |
| [`stock_gpzy_industry_data_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L620) | 东方财富网-数据中心-特色数据-股权质押-上市公司质押比例-行业数据 | 上市公司质押比例；序号、行业、平均质押比例、公司家数、质押总笔数 |
| [`stock_ggcg_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L679) | 东方财富网-数据中心-特色数据-高管持股 | 股东增减持；代码、最新价、涨跌幅、股东名称、持股变动信息-增减 |
| [`stock_gddh_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L745) | 东方财富网-数据中心-股东大会 | 股东大会；代码、简称、股东大会名称、召开开始日、股权登记日 |
| [`stock_gdfx_free_top_10_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L806) | 东方财富网-个股-十大流通股东 | 十大流通股东（个股）；名次、股东名称、股东性质、股份类型、持股数 |
| [`stock_gdfx_top_10_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L863) | 东方财富网-个股-十大股东 | 十大股东（个股）；名次、股东名称、股份类型、持股数、占总股本持股比例 |
| [`stock_gdfx_free_holding_change_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L918) | 东方财富网-数据中心-股东分析-股东持股变动统计-十大流通股东 | 股东持股变动统计-十大流通股东；序号、股东名称、股东类型、期末持股只数统计-总持有、期末持股只数统计-新进 |
| [`stock_gdfx_holding_change_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L976) | 东方财富网-数据中心-股东分析-股东持股变动统计-十大股东 | 股东持股变动统计-十大股东；序号、股东名称、股东类型、期末持股只数统计-总持有、期末持股只数统计-新进 |
| [`stock_management_change_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1034) | 同花顺-公司大事-高管持股变动 | 高管持股变动统计；变动日期、变动人、与公司高管关系、变动数量、交易均价 |
| [`stock_shareholder_change_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1088) | 同花顺-公司大事-股东持股变动 | 股东持股变动统计；公告日期、变动股东、变动数量、交易均价、剩余股份总数 |
| [`stock_gdfx_free_holding_analyse_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1140) | 东方财富网-数据中心-股东分析-股东持股分析-十大流通股东 | 股东持股分析-十大流通股东；序号、股东名称、股东类型、股票代码、股票简称 |
| [`stock_gdfx_holding_analyse_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1204) | 东方财富网-数据中心-股东分析-股东持股分析-十大股东 | 股东持股分析-十大股东；序号、股东名称、股东类型、股票代码、股票简称 |
| [`stock_gdfx_free_holding_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1267) | 东方财富网-数据中心-股东分析-股东持股明细-十大流通股东 | 股东持股明细-十大流通股东；序号、股东名称、股东类型、股票代码、股票简称 |
| [`stock_gdfx_holding_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1329) | 东方财富网-数据中心-股东分析-股东持股明细-十大股东 | 股东持股明细-十大股东；序号、股东名称、股东排名、股票代码、股票简称 |
| [`stock_gdfx_free_holding_statistics_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1393) | 东方财富网-数据中心-股东分析-股东持股统计-十大股东 | 股东持股统计-十大流通股东；序号、股东名称、股东类型、统计次数、公告日后涨幅统计-10个交易日-平均涨幅 |
| [`stock_gdfx_holding_statistics_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1455) | 东方财富网-数据中心-股东分析-股东持股统计-十大股东 | 股东持股统计-十大股东；序号、股东名称、股东类型、统计次数、公告日后涨幅统计-10个交易日-平均涨幅 |
| [`stock_gdfx_free_holding_teamwork_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1517) | 东方财富网-数据中心-股东分析-股东协同-十大流通股东 | 股东协同-十大流通股东；序号、股东名称、股东类型、协同股东名称、协同股东类型 |
| [`stock_gdfx_holding_teamwork_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1573) | 东方财富网-数据中心-股东分析-股东协同-十大股东 | 股东协同-十大股东；序号、股东名称、股东类型、协同股东名称、协同股东类型 |
| [`stock_zh_a_gdhs`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1629) | 东方财富网-数据中心-特色数据-股东户数数据 | 股东户数；代码、最新价、涨跌幅、股东户数-本次、股东户数-上次 |
| [`stock_zh_a_gdhs_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1694) | 东方财富网-数据中心-特色数据-股东户数详情 | 股东户数详情；股东户数统计截止日、区间涨跌幅、股东户数-本次、股东户数-上次、股东户数-增减 |
| [`stock_circulate_stock_holder`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1801) | 新浪财经-股东股本-流通股东 | 流通股东；截止日期、公告日期、编号、股东名称、持股数量 |
| [`stock_fund_stock_holder`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1856) | 新浪财经-股本股东-基金持股 | 基金持股；基金名称、基金代码、持仓数量、占流通股比例、持股市值 |
| [`stock_main_stock_holder`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1911) | 新浪财经-股本股东-主要股东 | 主要股东；编号、股东名称、持股数量、持股比例、股本性质 |
| [`stock_institute_hold`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L1972) | 新浪财经-机构持股-机构持股一览表 | 机构持股一览表；证券代码、证券简称、机构数、机构数变化、持股比例 |
| [`stock_institute_hold_detail`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L2029) | 新浪财经-机构持股-机构持股详情 | 机构持股详情；持股机构类型、持股机构代码、持股机构简称、持股机构全称、持股数 |
| [`stock_report_fund_hold`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L2096) | 东方财富网-数据中心-主力数据-基金持仓，返回指定财报期的股票代码、股票简称和持仓变动等数据 | 基金持股；序号、股票代码、股票简称、持有基金家数、持股总数 |
| [`stock_report_fund_hold_detail`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L2154) | 东方财富网-数据中心-主力数据-基金持仓-基金持仓明细表 | 基金持股明细；序号、股票代码、股票简称、持股数、持股市值 |
| [`stock_yzxdr_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_holder.md#L2205) | 东方财富网-数据中心-特色数据-一致行动人 | 一致行动人；序号、股票代码、股票简称、一致行动人、股东排名 |
