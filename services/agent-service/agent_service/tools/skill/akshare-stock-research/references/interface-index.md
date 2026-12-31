# 股票数据-研报、预测与资讯：接口索引（38 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_analyst_rank_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L8) | 东方财富网-数据中心-研究报告-东方财富分析师指数 | 分析师指数排行；序号、分析师名称、分析师单位、年度指数、xxxx年收益率 |
| [`stock_analyst_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L73) | 东方财富网-数据中心-研究报告-东方财富分析师指数-分析师详情 | 分析师详情；字段以真实返回和契约为准 |
| [`stock_news_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L225) | 东方财富指定个股的新闻资讯数据 | 个股新闻；关键词、新闻标题、新闻内容、发布时间、文章来源 |
| [`stock_news_main_cx`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L280) | 财新网-财新数据通-最新 | 财经内容精选；tag、summary、url |
| [`stock_zdhtmx_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L334) | 东方财富网-数据中心-重大合同-重大合同明细 | 重大合同；序号、股票代码、股票简称、签署主体、签署主体-与上市公司关系 |
| [`stock_research_report_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L399) | 东方财富网-数据中心-研究报告-个股研报 | 个股研报；序号、股票代码、股票简称、报告名称、东财评级；文档线索需读取原文 |
| [`stock_notice_report`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L464) | 东方财富网-数据中心-公告大全-沪深京 A 股公告 | 沪深京 A 股公告；代码、公告标题、公告类型、公告日期、网址 |
| [`stock_individual_notice_report`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L520) | 东方财富网-数据中心-公告大全-个股 | 沪深京 A 股个股公告；代码、公告标题、公告类型、公告日期、网址 |
| [`stock_institute_recommend`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L585) | 新浪财经-机构推荐池-具体指标的数据 | 机构推荐池；字段以真实返回和契约为准 |
| [`stock_institute_recommend_detail`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L639) | 新浪财经-机构推荐池-股票评级记录 | 股票评级记录；股票代码、股票名称、目标价、最新评级、评级机构 |
| [`stock_rating_forecast_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L699) | 巨潮资讯-数据中心-评级预测-投资评级 | 投资评级；证券代码、证券简称、发布日期、研究机构简称、研究员名称 |
| [`stock_industry_clf_hist_sw`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L759) | 申万宏源研究-行业分类-全部行业分类 | 申万个股行业分类变动历史；symbol、start_date、industry_code、update_time；文档线索需读取原文 |
| [`stock_industry_pe_ratio_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L812) | 巨潮资讯-数据中心-行业分析-行业市盈率 | 行业市盈率；变动日期、行业分类、行业层级、行业编码、行业名称 |
| [`stock_new_gh_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L874) | 巨潮资讯-数据中心-新股数据-新股过会 | 新股过会；公司名称、上会日期、审核类型、审议内容、审核结果 |
| [`stock_new_ipo_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L928) | 巨潮资讯-数据中心-新股数据-新股发行 | 新股发行；证劵代码、证券简称、上市日期、申购日期、发行价 |
| [`stock_share_hold_change_sse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L990) | 上海证券交易所-披露-监管信息公开-公司监管-董董监高人员股份变动 | 董监高及相关人员持股变动-上证；公司代码、公司名称、姓名、职务、股票种类 |
| [`stock_share_hold_change_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1068) | 深圳证券交易所-信息披露-监管信息公开-董监高人员股份变动 | 董监高及相关人员持股变动-深证；证券代码、证券简称、董监高姓名、变动日期、变动股份数量 |
| [`stock_share_hold_change_bse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1127) | 北京证券交易所-信息披露-监管信息-董监高及相关人员持股变动 | 董监高及相关人员持股变动-北证；代码、简称、姓名、职务、变动日期 |
| [`stock_hold_num_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1182) | 巨潮资讯-数据中心-专题统计-股东股本-股东人数及持股集中度 | 股东人数及持股集中度；证券代码、证券简称、变动日期、本期股东人数、上期股东人数 |
| [`stock_share_change_all_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1240) | 巨潮资讯-数据中心-专题统计-股东股本-股本变动 | 股本变动；证券代码、证券简称、交易市场、公告日期、变动日期 |
| [`stock_hold_control_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1299) | 巨潮资讯-数据中心-专题统计-股东股本-实际控制人持股变动 | 实际控制人持股变动；证券代码、证券简称、变动日期、实际控制人名称、控股数量 |
| [`stock_hold_management_detail_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1356) | 巨潮资讯-数据中心-专题统计-股东股本-高管持股变动明细 | 高管持股变动明细；证券代码、证券简称、截止日期、公告日期、高管姓名 |
| [`stock_hold_management_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1421) | 东方财富网-数据中心-特色数据-高管持股-董监高及相关人员持股变动明细 | 董监高及相关人员持股变动明细；日期、代码、变动人、变动股数、成交均价 |
| [`stock_hold_management_person_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1486) | 东方财富网-数据中心-特色数据-高管持股-人员增减持股变动明细 | 人员增减持股变动明细；日期、代码、变动人、变动股数、成交均价 |
| [`stock_cg_guarantee_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1544) | 巨潮资讯-数据中心-专题统计-公司治理-对外担保 | 对外担保；证券代码、证券简称、公告统计区间、担保笔数、担保金额 |
| [`stock_cg_lawsuit_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1602) | 巨潮资讯-数据中心-专题统计-公司治理-公司诉讼 | 公司诉讼；证券代码、证券简称、公告统计区间、诉讼次数、诉讼金额 |
| [`stock_cg_equity_mortgage_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1659) | 巨潮资讯-数据中心-专题统计-公司治理-股权质押 | 股权质押；股票代码、股票简称、公告日期、出质人、质权人 |
| [`stock_target_price_js`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1761) | 美港电讯-美港目标价数据 | 美港目标价；日期、个股名称、评级、先前目标价、最新目标价 |
| [`stock_qsjy_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1815) | 东方财富网-数据中心-特色数据-券商业绩月报 | 券商业绩月报；简称、代码、当月净利润-净利润、当月净利润-同比增长、当月净利润-环比增长 |
| [`stock_profit_forecast_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1904) | 东方财富网-数据中心-研究报告-盈利预测；该数据源网页端返回数据有异常，本接口已修复该异常 | 盈利预测-东方财富；序号、代码、研报数、机构投资评级（近六个月）-买入、机构投资评级（近六个月）-增持 |
| [`stock_hk_profit_forecast_et`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L1966) | 经济通-公司资料-盈利预测 | 港股盈利预测-经济通；字段以真实返回和契约为准 |
| [`stock_profit_forecast_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L2038) | 同花顺-盈利预测 | 盈利预测-同花顺；字段以真实返回和契约为准 |
| [`stock_news_cjzc_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L2191) | 东方财富-财经早餐 | 财经早餐-东财财富；标题、摘要、发布时间、链接 |
| [`stock_news_global_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L2244) | 东方财富-全球财经快讯 | 全球财经快讯-东财财富；标题、摘要、发布时间、链接 |
| [`stock_news_global_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L2297) | 新浪财经-全球财经快讯 | 全球财经快讯-新浪财经；时间、内容 |
| [`stock_news_global_futu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L2356) | 富途牛牛-快讯 | 快讯-富途牛牛；标题、内容、发布时间、链接 |
| [`stock_news_global_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L2448) | 同花顺财经-全球财经直播 | 全球财经直播-同花顺财经；标题、内容、发布时间、链接 |
| [`stock_news_global_cls`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_research.md#L2510) | 财联社-电报 | 电报-财联社；标题、内容、发布日期、发布时间 |
