# 股票数据-行情数据：接口索引（81 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_summary_sse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L10) | 上海证券交易所-股票数据总貌 | 上海证券交易所；项目、股票、科创板、主板 |
| [`stock_summary_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L61) | 深圳证券交易所-市场总貌-证券类别统计 | 证券类别统计；证券类别、数量、成交金额、总市值、流通市值；文档线索需读取原文 |
| [`stock_area_summary_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L118) | 深圳证券交易所-市场总貌-地区交易排序 | 地区交易排序；序号、地区、总交易额、占市场、股票交易额；文档线索需读取原文 |
| [`stock_sector_summary_szse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L256) | 深圳证券交易所-统计资料-股票行业成交数据 | 股票行业成交；项目名称、项目名称-英文、交易天数、成交金额-人民币元、成交金额-占总计 |
| [`stock_deal_daily_sse`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L326) | 上海证券交易所-数据-股票数据-成交概况-股票成交概况-每日股票情况 | 上海证券交易所-每日概况；单日情况、股票、主板A、主板B、科创板 |
| [`stock_individual_info_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L377) | 东方财富-个股-股票信息 | 个股信息查询-东财；item、value |
| [`stock_individual_basic_info_xq`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L427) | 雪球财经-个股-公司概况-公司简介 | 个股信息查询-雪球；item、value |
| [`stock_bid_ask_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L506) | 东方财富-行情报价 | 行情报价；item、value |
| [`stock_zh_a_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L585) | 东方财富网-沪深京 A 股-实时行情数据 | 沪深京 A 股；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_sh_a_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L657) | 东方财富网-沪 A 股-实时行情数据 | 沪 A 股；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_sz_a_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L729) | 东方财富网-深 A 股-实时行情数据 | 深 A 股；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_bj_a_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L801) | 东方财富网-京 A 股-实时行情数据 | 京 A 股；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_new_a_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L873) | 东方财富网-新股-实时行情数据 | 新股；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_cy_a_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L946) | 东方财富网-创业板-实时行情 | 创业板；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_kc_a_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1018) | 东方财富网-科创板-实时行情 | 科创板；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_zh_ab_comparison_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1090) | 东方财富网-行情中心-沪深京个股-AB股比价-全部AB股比价 | AB 股比价；序号、B股代码、B股名称、最新价B、涨跌幅B |
| [`stock_zh_a_spot_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1149) | 新浪财经-沪深京 A 股数据，重复运行本函数会被新浪暂时封 IP，建议增加时间间隔；接口请求当前内置 15 秒超时，避免上游长时间无响应时进程一直阻塞 | 实时行情数据-新浪；代码、最新价、涨跌额、涨跌幅、买入 |
| [`stock_zh_a_spot_tx`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1212) | 腾讯证券-沪深京 A 股的实时行情数据 | 实时行情数据-腾讯；code、hsl、lb、ltsz、name |
| [`stock_individual_spot_xq`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1289) | 雪球-行情中心-个股 | 实时行情数据-雪球；item、value |
| [`stock_zh_a_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1368) | 东方财富-沪深京 A 股日频率数据；历史行情数据按日频率更新，当日收盘价请在收盘后获取 | 历史行情数据-东财；日期、股票代码、开盘、收盘、最高 |
| [`stock_zh_a_hist_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1510) | 新浪财经-沪深京 A 股及 ETF/LOF 的数据，历史数据按日频率更新；注意其中的 **sh689009** 为 CDR，请 通过 **ak.stock_zh_a_cdr_hist_sina** 接口获取；period 可选日线、周线、月线 | 历史行情数据-新浪；字段以真实返回和契约为准 |
| [`stock_zh_a_hist_tx`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1752) | 腾讯证券-日频-股票历史数据；历史数据按日频率更新，当日收盘价请在收盘后获取 | 历史行情数据-腾讯；date、open、close、high、low |
| [`stock_zh_a_hist_min_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1875) | 新浪财经-沪深京 A 股股票或者指数的分时数据，目前可以获取 1, 5, 15, 30, 60 分钟的数据频率，可以指定是否复权 | 分时数据-新浪；day、open、high、low、close |
| [`stock_zh_a_hist_min_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L1933) | 东方财富网-行情首页-沪深京 A 股-每日分时行情；该接口只能获取近期的分时数据，注意时间周期的设置 | 分时数据-东财；字段以真实返回和契约为准 |
| [`stock_intraday_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2075) | 东方财富-分时数据 | 日内分时数据-东财；时间、成交价、手数、买卖盘性质 |
| [`stock_intraday_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2128) | 新浪财经-日内分时数据 | 日内分时数据-新浪；symbol、name、ticktime、price、volume |
| [`stock_zh_a_tick_tx`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2185) | 腾讯财经-指定股票最近一个交易日的分笔成交数据 | 分笔数据-腾讯；成交时间、成交价格、价格变动、成交量、成交金额 |
| [`stock_zh_a_hist_pre_min_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2240) | 东方财富-股票行情-盘前数据 | 盘前数据；时间、开盘、收盘、最高、最低 |
| [`stock_zh_growth_comparison_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2301) | 东方财富-行情中心-同行比较-成长性比较 | 成长性比较；代码、简称、基本每股收益增长率-3年复合、基本每股收益增长率-24A、基本每股收益增长率-TTM |
| [`stock_zh_valuation_comparison_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2368) | 东方财富-行情中心-同行比较-估值比较 | 估值比较；排名、代码、简称、PEG、市盈率-24A |
| [`stock_zh_dupont_comparison_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2435) | 东方财富-行情中心-同行比较-杜邦分析比较 | 杜邦分析比较；代码、简称、ROE-3年平均、ROE-22A、ROE-23A |
| [`stock_zh_scale_comparison_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2500) | 东方财富-行情中心-同行比较-公司规模 | 公司规模；代码、简称、总市值、总市值排名、流通市值 |
| [`stock_zh_a_cdr_hist_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2550) | 上海证券交易所-科创板-CDR；period 可选日线、周线、月线 | 历史行情数据；date、prevclose、open、high、low |
| [`stock_zh_b_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2620) | 东方财富网-实时行情数据 | 实时行情数据-东财；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_zh_b_spot_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2691) | B 股数据是从新浪财经获取的数据，重复运行本函数会被新浪暂时封 IP，建议增加时间间隔 | 实时行情数据-新浪；代码、最新价、涨跌额、涨跌幅、买入 |
| [`stock_zh_b_hist_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2754) | B 股数据是从新浪财经获取的数据，历史数据按日频率更新；period 可选日线、周线、月线 | 历史行情数据；字段以真实返回和契约为准 |
| [`stock_zh_b_hist_min_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L2943) | 新浪财经 B 股股票或者指数的分时数据，目前可以获取 1, 5, 15, 30, 60 分钟的数据频率，可以指定是否复权 | 分时数据；day、open、high、low、close |
| [`stock_zh_a_new`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3000) | 新浪财经-行情中心-沪深股市-次新股 | 次新股；symbol、code、name、open、high |
| [`stock_zh_a_st_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3058) | 东方财富网-行情中心-沪深个股-风险警示板 | 风险警示板；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_zh_a_new_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3124) | 东方财富网-行情中心-沪深个股-新股 | 新股；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_xgsr_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3190) | 同花顺-数据中心-新股数据-新股上市首日 | 新股上市首日；序号、股票代码、股票简称、上市日期、发行价 |
| [`stock_ipo_benefit_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3251) | 同花顺-数据中心-新股数据-IPO受益股 | IPO 受益股；序号、股票代码、股票简称、收盘价、涨跌幅 |
| [`stock_zh_a_stop_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3309) | 东方财富网-行情中心-沪深个股-两网及退市 | 两网及退市；序号、代码、最新价、涨跌幅、涨跌额 |
| [`stock_zh_kcb_spot_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3376) | 新浪财经-科创板股票实时行情数据 | 实时行情数据；代码、最新价、涨跌额、涨跌幅、买入 |
| [`stock_zh_kcb_hist_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3443) | 新浪财经-科创板股票历史行情数据；period 可选日线、周线、月线 | 历史行情数据；字段以真实返回和契约为准 |
| [`stock_zh_kcb_report_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3519) | 东方财富-科创板报告数据 | 科创板公告；代码、公告标题、公告类型、公告日期、公告代码 |
| [`stock_zh_ah_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3577) | 东方财富网-行情中心-沪深港通-AH股比价-实时行情，延迟 15 分钟更新 | 实时行情数据-东财；序号、H股代码、最新价-HKD、H股-涨跌幅、A股代码 |
| [`stock_zh_ah_spot_tx`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3636) | A+H 股数据是从腾讯财经获取的数据，延迟 15 分钟更新 | 实时行情数据-腾讯；代码、最新价、涨跌幅、涨跌额、买入 |
| [`stock_zh_ah_daily_tx`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3698) | 腾讯财经-A+H 股数据 | 历史行情数据；日期、开盘、收盘、最高、最低 |
| [`stock_zh_ah_name_tx`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3757) | A+H 股数据是从腾讯财经获取的数据，历史数据按日频率更新 | A+H股票字典；代码 |
| [`stock_us_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3810) | 东方财富网-美股-实时行情 | 实时行情数据-东财；序号、最新价、涨跌额、涨跌幅、开盘价 |
| [`stock_us_spot_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3875) | 新浪财经-美股；获取的数据有 15 分钟延迟；建议使用 ak.stock_us_spot_em() 来获取数据 | 实时行情数据-新浪；字段以真实返回和契约为准 |
| [`stock_us_name_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L3960) | 新浪财经-美股的英文名称、中文名称与代码，代码可作为 stock_us_hist_sina 的 symbol 参数 | 美股-代码与名称；name、cname、symbol |
| [`stock_us_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4000) | 东方财富网-行情-美股-每日行情 | 历史行情数据-东财；日期、开盘、收盘、最高、最低 |
| [`stock_individual_basic_info_us_xq`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4064) | 雪球-个股-公司概况-公司简介 | 个股信息查询-雪球；item、value |
| [`stock_us_hist_min_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4140) | 东方财富网-行情首页-美股-每日分时行情 | 分时数据-东财；时间、开盘、收盘、最高、最低 |
| [`stock_us_hist_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4198) | 美股历史行情数据，设定 adjust="qfq" 则返回前复权后的数据，默认 adjust=""，则返回未复权的数据，历史数据按日频率更新；period 可选日线、周线、月线 | 历史行情数据-新浪；字段以真实返回和契约为准 |
| [`stock_us_pink_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4321) | 美股粉单市场的实时行情数据 | 粉单市场；序号、最新价、涨跌额、涨跌幅、开盘价 |
| [`stock_us_famous_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4381) | 美股-知名美股的实时行情数据 | 知名美股；序号、最新价、涨跌额、涨跌幅、开盘价 |
| [`stock_hk_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4466) | 所有港股的实时行情数据；该数据有 15 分钟延时 | 实时行情数据-东财；序号、代码、最新价、涨跌额、涨跌幅 |
| [`stock_hk_main_board_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4526) | 港股主板的实时行情数据；该数据有 15 分钟延时 | 港股主板实时行情数据-东财；序号、代码、最新价、涨跌额、涨跌幅 |
| [`stock_hk_spot_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4586) | 获取所有港股的实时行情数据 15 分钟延时 | 实时行情数据-新浪；日期时间、代码、中文名称、英文名称、交易类型 |
| [`stock_individual_basic_info_hk_xq`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4651) | 雪球-个股-公司概况-公司简介 | 个股信息查询-雪球；item、value |
| [`stock_hk_hist_min_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4713) | 东方财富网-行情首页-港股-每日分时行情 | 分时数据-东财；字段以真实返回和契约为准 |
| [`stock_hk_hist_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4819) | 港股-历史行情数据，可以选择返回复权后数据，更新频率为日频 | 历史行情数据-东财；字段以真实返回和契约为准 |
| [`stock_hk_hist_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L4969) | 港股-历史行情数据，可以选择返回复权后数据，更新频率为日频；period 可选日线、周线、月线 | 历史行情数据-新浪；字段以真实返回和契约为准 |
| [`stock_hk_famous_spot_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5106) | 东方财富网-行情中心-港股市场-知名港股实时行情数据 | 知名港股；序号、代码、最新价、涨跌额、涨跌幅 |
| [`stock_hk_security_profile_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5167) | 东方财富-港股-证券资料 | 证券资料；证券代码、证券简称、上市日期、证券类型、发行价 |
| [`stock_hk_company_profile_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5220) | 东方财富-港股-公司资料 | 公司资料；公司名称、英文名称、注册地、注册地址、公司成立日期 |
| [`stock_hk_financial_indicator_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5276) | 东方财富-港股-核心必读-最新指标 | 财务指标；基本每股收益(元)、每股净资产(元)、法定股本(股)、每手股、每股股息TTM(港元) |
| [`stock_hk_dividend_payout_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5336) | 东方财富-港股-核心必读-分红派息 | 分红派息；最新公告日期、财政年度、分红方案、分配类型、除净日 |
| [`stock_hk_growth_comparison_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5402) | 东方财富-港股-行业对比-成长性对比 | 成长性对比；代码、简称、基本每股收益同比增长率、基本每股收益同比增长率排名、营业收入同比增长率 |
| [`stock_hk_valuation_comparison_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5450) | 东方财富-港股-行业对比-估值对比 | 估值对比；代码、简称、市盈率-TTM、市盈率-TTM排名、市盈率-LYR |
| [`stock_hk_scale_comparison_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5507) | 东方财富-港股-行业对比-规模对比 | 规模对比；代码、简称、总市值、总市值排名、流通市值 |
| [`stock_changes_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5556) | 东方财富-行情中心-盘口异动数据 | 盘口异动；时间、代码、板块、相关信息 |
| [`stock_zt_pool_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5612) | 东方财富网-行情中心-涨停板行情-涨停股池 | 涨停股池；序号、代码、涨跌幅、最新价、成交额 |
| [`stock_zt_pool_previous_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5677) | 东方财富网-行情中心-涨停板行情-昨日涨停股池 | 昨日涨停股池；序号、代码、涨跌幅、最新价、涨停价 |
| [`stock_zt_pool_strong_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5790) | 东方财富网-行情中心-涨停板行情-强势股池 | 强势股池；序号、代码、涨跌幅、最新价、涨停价 |
| [`stock_zt_pool_sub_new_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5855) | 东方财富网-行情中心-涨停板行情-次新股池 | 次新股池；序号、代码、涨跌幅、最新价、涨停价 |
| [`stock_zt_pool_zbgc_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5920) | 东方财富网-行情中心-涨停板行情-炸板股池 | 炸板股池；序号、代码、涨跌幅、最新价、涨停价 |
| [`stock_zt_pool_dtgc_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_quote.md#L5990) | 东方财富网-行情中心-涨停板行情-跌停股池 | 跌停股池；序号、代码、涨跌幅、最新价、成交额 |
