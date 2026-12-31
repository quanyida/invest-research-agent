# 股票数据-板块与热度：接口索引（46 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_comment_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L6) | 东方财富网-数据中心-特色数据-千股千评 | 千股千评；序号、代码、最新价、涨跌幅、换手率 |
| [`stock_comment_detail_zlkp_jgcyd_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L73) | 东方财富网-数据中心-特色数据-千股千评-主力控盘-机构参与度 | 机构参与度；交易日、机构参与度 |
| [`stock_comment_detail_zhpj_lspf_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L156) | 东方财富网-数据中心-特色数据-千股千评-综合评价-历史评分 | 历史评分；交易日、评分 |
| [`stock_comment_detail_scrd_focus_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L227) | 东方财富网-数据中心-特色数据-千股千评-市场热度-用户关注指数 | 用户关注指数；交易日、用户关注指数 |
| [`stock_comment_detail_scrd_desire_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L296) | 东方财富网-数据中心-特色数据-千股千评-市场热度-市场参与意愿 | 市场参与意愿；交易日期、股票代码、参与意愿、5日平均参与意愿、参与意愿变化 |
| [`stock_sector_spot`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L346) | 新浪行业-板块行情 | 板块行情；label、板块、公司家数、平均价格、涨跌额 |
| [`stock_sector_detail`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L445) | 新浪行业-板块行情-成份详情，由于新浪网页提供的统计数据有误，部分行业数量大于统计数 | 板块详情；symbol、code、name、trade、pricechange |
| [`stock_classify_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L516) | 新浪财经-行情中心-按分类（申万行业、申万二级、热门概念、地域板块）列出全部分类下的股票及其实时行情，返回新浪行情列表的字段并附带所属分类 | 新浪-分类股票列表；字段以真实返回和契约为准 |
| [`stock_board_concept_index_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L556) | 同花顺-板块-概念板块-指数日频率数据 | 同花顺-概念板块指数；日期、开盘价、最高价、最低价、收盘价 |
| [`stock_board_concept_info_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L614) | 同花顺-板块-概念板块-板块简介 | 同花顺-概念板块简介；项目、值 |
| [`stock_board_concept_name_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L663) | 同花顺-板块-概念板块的名称与代码，名称可作为同花顺概念板块其他接口的 symbol 参数 | 同花顺-概念板块名称；name、code |
| [`stock_board_concept_summary_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L714) | 同花顺-数据中心-概念板块-概念时间表，包含概念的添加日期、驱动事件、龙头股与成份股数量 | 同花顺-概念时间表；日期、概念名称、驱动事件、龙头股、成分股数量 |
| [`stock_board_concept_name_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L807) | 东方财富网-行情中心-沪深京板块-概念板块 | 东方财富-概念板块；排名、板块名称、板块代码、最新价、涨跌额 |
| [`stock_board_concept_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L869) | 东方财富网-行情中心-沪深京板块-概念板块-实时行情 | 东方财富-概念板块-实时行情；item、value |
| [`stock_board_concept_cons_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L918) | 东方财富-沪深板块-概念板块-板块成份 | 东方财富-成份股；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_board_concept_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L983) | 东方财富-沪深板块-概念板块-历史行情数据 | 东方财富-指数；日期、开盘、收盘、最高、最低 |
| [`stock_board_concept_hist_min_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1049) | 东方财富-沪深板块-概念板块-分时历史行情数据 | 东方财富-指数-分时；字段以真实返回和契约为准 |
| [`stock_board_industry_summary_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1152) | 同花顺-同花顺行业一览表 | 同花顺-同花顺行业一览表；序号、板块、涨跌幅、总成交量、总成交额 |
| [`stock_board_industry_info_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1213) | 同花顺-板块-行业板块-指定行业的板块简介（今开、昨收、成交量、资金净流入等） | 同花顺-行业板块简介；项目、值 |
| [`stock_board_industry_name_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1262) | 同花顺-板块-行业板块的名称与代码，名称可作为同花顺行业板块其他接口的 symbol 参数 | 同花顺-行业板块名称；name、code |
| [`stock_board_industry_index_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1313) | 同花顺-板块-行业板块-指数日频率数据 | 同花顺-指数；日期、开盘价、最高价、最低价、收盘价 |
| [`stock_board_industry_name_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1371) | 东方财富-沪深京板块-行业板块 | 东方财富-行业板块；排名、板块名称、板块代码、最新价、涨跌额 |
| [`stock_board_industry_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1433) | 东方财富网-沪深板块-行业板块-实时行情 | 东方财富-行业板块-实时行情；item、value |
| [`stock_board_industry_cons_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1482) | 东方财富-沪深板块-行业板块-板块成份 | 东方财富-成份股；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_board_industry_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1573) | 东方财富-沪深板块-行业板块-历史行情数据 | 东方财富-指数-日频；日期、开盘、收盘、最高、最低 |
| [`stock_board_industry_hist_min_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1637) | 东方财富-沪深板块-行业板块-分时历史行情数据 | 东方财富-指数-分时；字段以真实返回和契约为准 |
| [`stock_hot_follow_xq`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1742) | 雪球-沪深股市-热度排行榜-关注排行榜 | 关注排行榜；股票代码、股票简称、关注、最新价 |
| [`stock_hot_tweet_xq`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1795) | 雪球-沪深股市-热度排行榜-讨论排行榜 | 讨论排行榜；股票代码、股票简称、关注、最新价 |
| [`stock_hot_deal_xq`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1848) | 雪球-沪深股市-热度排行榜-交易排行榜 | 交易排行榜；股票代码、股票简称、关注、最新价 |
| [`stock_hot_rank_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1903) | 东方财富网站-股票热度 | 人气榜-A股；当前排名、代码、股票名称、最新价、涨跌额 |
| [`stock_hot_up_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L1958) | 东方财富-个股人气榜-飙升榜 | 飙升榜-A股；排名较昨日变动、当前排名、代码、股票名称、最新价 |
| [`stock_hk_hot_rank_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2014) | 东方财富-个股人气榜-人气榜-港股市场 | 人气榜-港股；当前排名、代码、股票名称、最新价、涨跌幅 |
| [`stock_hot_rank_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2069) | 东方财富网-股票热度-历史趋势及粉丝特征 | A股；时间、排名、证券代码、新晋粉丝、铁杆粉丝 |
| [`stock_hk_hot_rank_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2123) | 东方财富网-股票热度-历史趋势 | 港股；时间、排名、证券代码 |
| [`stock_irm_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2176) | 互动易-提问 | 互动易-提问；股票代码、公司简称、行业、行业代码、问题 |
| [`stock_irm_ans_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2239) | 互动易-回答 | 互动易-回答；股票代码、公司简称、问题、回答内容、提问者 |
| [`stock_sns_sseinfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2285) | 上证e互动-提问与回答 | 上证e互动；股票代码、公司简称、问题、回答、问题时间 |
| [`stock_hot_rank_detail_realtime_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2346) | 东方财富网-个股人气榜-实时变动 | A股；时间、排名 |
| [`stock_hk_hot_rank_detail_realtime_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2396) | 东方财富网-个股人气榜-实时变动 | 港股；时间、排名 |
| [`stock_hot_keyword_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2446) | 东方财富-个股人气榜-热门关键词 | 热门关键词；时间、股票代码、概念名称、概念代码、热度 |
| [`stock_inner_trade_xq`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2498) | 雪球-行情中心-沪深股市-内部交易 | 内部交易；股票代码、股票名称、变动日期、变动人、变动股数 |
| [`stock_hot_rank_latest_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2558) | 东方财富-个股人气榜-最新排名 | A股；item、value |
| [`stock_hk_hot_rank_latest_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2607) | 东方财富-个股人气榜-最新排名 | 港股；item、value |
| [`stock_hot_search_baidu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2656) | 百度股市通-热搜股票 | 热搜股票；名称/代码、涨跌幅、综合热度 |
| [`stock_hot_rank_relate_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2710) | 东方财富-个股人气榜-相关股票 | 相关股票；时间、股票代码、相关股票代码、涨跌幅 |
| [`stock_board_change_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_board.md#L2761) | 东方财富-行情中心-当日板块异动详情 | 板块异动详情；板块名称、涨跌幅、主力净流入、板块异动总次数、板块异动最频繁个股及所属类型-股票代码 |
