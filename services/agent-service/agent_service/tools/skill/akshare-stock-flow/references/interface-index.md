# 股票数据-资金与交易：接口索引（64 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_account_statistics_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L8) | 东方财富网-数据中心-特色数据-股票账户统计 | 股票账户统计月度；数据日期、新增投资者-数量、新增投资者-环比、新增投资者-同比、期末投资者-总量 |
| [`stock_hsgt_fund_flow_summary_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L68) | 东方财富网-数据中心-资金流向-沪深港通资金流向 | 沪深港通资金流向；交易日、类型、板块、资金方向、交易状态 |
| [`stock_sgt_settlement_exchange_rate_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L125) | 深港通-港股通业务信息-结算汇率 | 结算汇率-深港通；适用日期、买入结算汇兑比率、卖出结算汇兑比率、货币种类；文档线索需读取原文 |
| [`stock_sgt_settlement_exchange_rate_sse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L177) | 沪港通-港股通信息披露-结算汇兑 | 结算汇率-沪港通；适用日期、买入结算汇兑比率、卖出结算汇兑比率、货币种类 |
| [`stock_sgt_reference_exchange_rate_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L229) | 深港通-港股通业务信息-参考汇率 | 参考汇率-深港通；适用日期、参考汇率买入价、参考汇率卖出价、货币种类；文档线索需读取原文 |
| [`stock_sgt_reference_exchange_rate_sse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L281) | 沪港通-港股通信息披露-参考汇率 | 参考汇率-沪港通；适用日期、参考汇率买入价、参考汇率卖出价、货币种类 |
| [`stock_hk_ggt_components_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L334) | 东方财富网-行情中心-港股市场-港股通成份股 | 港股通成份股；序号、代码、最新价、涨跌额、涨跌幅 |
| [`stock_hsgt_fund_min_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L395) | 东方财富-数据中心-沪深港通-市场概括-分时数据 | 沪深港通分时数据；字段以真实返回和契约为准 |
| [`stock_hsgt_stock_statistics_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L486) | 东方财富网-数据中心-沪深港通-沪深港通持股-每日个股统计 | 每日个股统计；持股日期、股票代码、股票简称、当日收盘价、当日涨跌幅 |
| [`stock_hsgt_institution_statistics_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L548) | 东方财富网-数据中心-沪深港通-沪深港通持股-机构排行 | 机构排行；持股日期、机构名称、持股只数、持股市值、持股市值变化-1日 |
| [`stock_hsgt_sh_hk_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L607) | 东方财富网-行情中心-沪深港通-港股通（沪>港）-股票；按股票代码排序 | 沪深港通-港股通（沪>港）实时行情；序号、代码、最新价、涨跌额、涨跌幅 |
| [`stock_hsgt_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L668) | 东方财富网-数据中心-资金流向-沪深港通资金流向-沪深港通历史数据 | 沪深港通历史数据；字段以真实返回和契约为准 |
| [`stock_hsgt_individual_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L775) | 东方财富网-数据中心-沪深港通-沪深港通持股-具体股票 | 沪深港通持股-个股；字段以真实返回和契约为准 |
| [`stock_hsgt_individual_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L847) | 东方财富网-数据中心-沪深港通-沪深港通持股-具体股票-个股详情 | 沪深港通持股-个股详情；持股日期、当日收盘价、当日涨跌幅、机构名称、持股数量 |
| [`stock_fund_flow_individual_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L917) | 同花顺-数据中心-资金流向-个股资金流 | 个股资金流；字段以真实返回和契约为准 |
| [`stock_fund_flow_concept_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1015) | 同花顺-数据中心-资金流向-概念资金流 | 概念资金流；字段以真实返回和契约为准 |
| [`stock_fund_flow_industry_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1115) | 同花顺-数据中心-资金流向-行业资金流 | 行业资金流；字段以真实返回和契约为准 |
| [`stock_fund_flow_big_deal_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1215) | 同花顺-数据中心-资金流向-大单追踪 | 大单追踪；成交时间、股票代码、股票简称、成交价格、成交量 |
| [`stock_fund_flow_individual_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1275) | 东方财富网-数据中心-个股资金流向 | 个股资金流；日期、收盘价、涨跌幅、主力净流入-净额、主力净流入-净占比 |
| [`stock_fund_flow_individual_rank_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1338) | 东方财富网-数据中心-资金流向-排名 | 个股资金流排名；字段以真实返回和契约为准 |
| [`stock_fund_flow_market_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1579) | 东方财富网-数据中心-资金流向-大盘 | 大盘资金流；日期、上证-收盘价、上证-涨跌幅、深证-收盘价、深证-涨跌幅 |
| [`stock_fund_flow_sector_rank_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1643) | 东方财富网-数据中心-资金流向-板块资金流-排名 | 板块资金流排名；序号、今日涨跌幅、主力净流入-净额、主力净流入-净占比、超大单净流入-净额 |
| [`stock_fund_flow_main_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1709) | 东方财富网-数据中心-资金流向-主力净流入排名 | 主力净流入排名；序号、代码、最新价、今日排行榜-主力净占比、今日排行榜-今日排名 |
| [`stock_fund_flow_sector_summary_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1772) | 东方财富网-数据中心-资金流向-行业资金流-xx行业个股资金流 | 行业个股资金流；序号、代码、最新价、今日涨跌幅、今日主力净流入-净额 |
| [`stock_fund_flow_sector_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1855) | 东方财富网-数据中心-资金流向-行业资金流-行业历史资金流 | 行业历史资金流；日期、主力净流入-净额、主力净流入-净占比、超大单净流入-净额、超大单净流入-净占比 |
| [`stock_fund_flow_concept_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1915) | 东方财富网-数据中心-资金流向-概念资金流-概念历史资金流 | 概念历史资金流；日期、主力净流入-净额、主力净流入-净占比、超大单净流入-净额、超大单净流入-净占比 |
| [`stock_cyq_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L1975) | 东方财富网-概念板-行情中心-日K-筹码分布 | 筹码分布；日期、获利比例、平均成本、90成本-低、90成本-高 |
| [`stock_lhb_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2040) | 东方财富网-数据中心-龙虎榜单-龙虎榜详情 | 龙虎榜详情；序号、代码、上榜日、解读、收盘价 |
| [`stock_lhb_stock_detail_date_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2110) | 东方财富网-数据中心-龙虎榜单-指定股票历次登上龙虎榜的日期，可作为 stock_lhb_stock_detail_em 的 date 参数 | 个股龙虎榜上榜日期；序号、股票代码、交易日 |
| [`stock_lhb_stock_statistic_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2162) | 东方财富网-数据中心-龙虎榜单-个股上榜统计 | 个股上榜统计；序号、代码、最近上榜日、收盘价、涨跌幅 |
| [`stock_lhb_jgmmtj_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2231) | 东方财富网-数据中心-龙虎榜单-机构买卖每日统计 | 机构买卖每日统计；序号、代码、收盘价、涨跌幅、买方机构数 |
| [`stock_lhb_jgstatistic_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2297) | 东方财富网-数据中心-龙虎榜单-机构席位追踪 | 机构席位追踪；序号、代码、收盘价、涨跌幅、龙虎榜成交金额 |
| [`stock_lhb_hyyyb_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2362) | 东方财富网-数据中心-龙虎榜单-每日活跃营业部 | 每日活跃营业部；序号、营业部名称、上榜日、买入个股数、卖出个股数 |
| [`stock_lhb_yyb_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2422) | 东方财富网-数据中心-龙虎榜单-营业部历史交易明细-营业部交易明细 | 营业部详情数据-东财；序号、营业部代码、营业部名称、营业部简称、交易日期 |
| [`stock_lhb_yybph_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2490) | 东方财富网-数据中心-龙虎榜单-营业部排行 | 营业部排行；序号、营业部名称、上榜后1天-买入次数、上榜后1天-平均涨幅、上榜后1天-上涨概率 |
| [`stock_lhb_traderstatistic_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2556) | 东方财富网-数据中心-龙虎榜单-营业部统计 | 营业部统计；序号、营业部名称、龙虎榜成交金额、上榜次数、买入额 |
| [`stock_lhb_stock_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2613) | 东方财富网-数据中心-龙虎榜单-个股龙虎榜详情 | 个股龙虎榜详情；序号、交易营业部名称、买入金额、买入金额-占总成交比例、卖出金额 |
| [`stock_lh_yyb_most`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2668) | 龙虎榜-营业部排行-上榜次数最多 | 龙虎榜-营业部排行-上榜次数最多；序号、营业部名称、上榜次数、合计动用资金、年内上榜次数 |
| [`stock_lh_yyb_capital`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2724) | 龙虎榜-营业部排行-资金实力最强 | 龙虎榜-营业部排行-资金实力最强；序号、营业部名称、今日最高操作、今日最高金额、今日最高买入金额 |
| [`stock_lh_yyb_control`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2780) | 龙虎榜-营业部排行-抱团操作实力 | 龙虎榜-营业部排行-抱团操作实力；序号、营业部名称、携手营业部家数、年内最佳携手对象、年内最佳携手股票数 |
| [`stock_lhb_detail_daily_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2835) | 新浪财经-龙虎榜-每日详情 | 龙虎榜-每日详情；序号、股票代码、股票名称、收盘价、对应值 |
| [`stock_lhb_ggtj_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2936) | 新浪财经-龙虎榜-个股上榜统计 | 龙虎榜-个股上榜统计；股票代码、股票名称、上榜次数、累积购买额、累积卖出额 |
| [`stock_lhb_yytj_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L2993) | 新浪财经-龙虎榜-营业上榜统计 | 龙虎榜-营业上榜统计；营业部名称、上榜次数、累积购买额、买入席位数、累积卖出额 |
| [`stock_lhb_jgzz_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3049) | 新浪财经-龙虎榜-机构席位追踪 | 龙虎榜-机构席位追踪；股票代码、股票名称、累积买入额、买入次数、累积卖出额 |
| [`stock_lhb_jgmx_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3105) | 新浪财经-龙虎榜-机构席位成交明细 | 龙虎榜-机构席位成交明细；股票代码、股票名称、交易日期、机构席位买入额、机构席位卖出额 |
| [`stock_dzjy_sctj`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3162) | 东方财富网-数据中心-大宗交易-市场统计 | 市场统计；序号、交易日期、上证指数、上证指数涨跌幅、大宗交易成交总额 |
| [`stock_dzjy_mrmx`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3220) | 东方财富网-数据中心-大宗交易-每日明细 | 每日明细；字段以真实返回和契约为准 |
| [`stock_dzjy_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3390) | 东方财富网-数据中心-大宗交易-个股大宗交易明细 | 个股大宗交易明细；序号、交易日期、证券代码、证券简称、涨跌幅 |
| [`stock_dzjy_mrtj`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3453) | 东方财富网-数据中心-大宗交易-每日统计 | 每日统计；序号、交易日期、证券代码、证券简称、涨跌幅 |
| [`stock_dzjy_hygtj`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3515) | 东方财富网-数据中心-大宗交易-活跃 A 股统计 | 活跃 A 股统计；序号、证券代码、证券简称、最新价、涨跌幅 |
| [`stock_dzjy_hyyybtj`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3580) | 东方财富网-数据中心-大宗交易-活跃营业部统计 | 活跃营业部统计；序号、营业部名称、最近上榜日、次数总计-买入、次数总计-卖出 |
| [`stock_dzjy_yybph`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3638) | 东方财富网-数据中心-大宗交易-营业部排行 | 营业部排行；序号、营业部名称、上榜后1天-买入次数、上榜后1天-平均涨幅、上榜后1天-上涨概率 |
| [`stock_margin_ratio_pa`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3703) | 融资融券-标的证券名单及保证金比例查询 | 标的证券名单及保证金比例查询；证券代码、证券简称、融资比例、融券比例 |
| [`stock_margin_account_info`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3757) | 东方财富网-数据中心-融资融券-融资融券账户统计-两融账户信息 | 两融账户信息；日期、融资余额、融券余额、融资买入额、融券卖出额 |
| [`stock_margin_sse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3821) | 上海证券交易所-融资融券数据-融资融券汇总数据 | 融资融券汇总；信用交易日期、融资余额、融资买入额、融券余量、融券余量金额 |
| [`stock_margin_detail_sse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3878) | 上海证券交易所-融资融券数据-融资融券明细数据 | 融资融券明细；信用交易日期、标的证券代码、标的证券简称、融资余额、融资买入额 |
| [`stock_margin_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3938) | 深圳证券交易所-融资融券数据-融资融券汇总数据 | 融资融券汇总；融资买入额、融资余额、融券卖出量、融券余量、融券余额 |
| [`stock_margin_detail_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L3982) | 深圳证券交易所-融资融券数据-融资融券交易明细数据 | 融资融券明细；证券代码、证券简称、融资买入额、融资余额、融券卖出量；文档线索需读取原文 |
| [`stock_margin_underlying_info_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L4039) | 深圳证券交易所-融资融券数据-标的证券信息 | 标的证券信息；证券代码、证券简称、融资标的、融券标的、当日可融资；文档线索需读取原文 |
| [`stock_margin_bse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L4097) | 北京证券交易所-融资融券数据-融资融券汇总数据 | 融资融券汇总；融资买入额、融资余额、融券卖出量、融券余量、融券余额 |
| [`stock_margin_detail_bse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L4141) | 北京证券交易所-融资融券数据-融资融券交易明细数据 | 融资融券明细；证券代码、证券简称、融资买入额、融资余额、融券卖出量 |
| [`stock_margin_underlying_info_bse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L4191) | 北京证券交易所-融资融券数据-标的证券信息 | 标的证券信息；证券代码、证券简称、融资标的、融券标的、当日可融资 |
| [`stock_margin_sse_js`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L4241) | 上海融资融券报告，数据区间从 20100331-至今 | 上海融资融券报告；日期、融资余额、融资买入额、融券余量、融券余额 |
| [`stock_margin_szse_js`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_flow.md#L4297) | 深圳融资融券报告，数据区间从 20100331-至今 | 深圳融资融券报告；日期、融资买入额、融资余额、融券卖出量、融券余量 |
