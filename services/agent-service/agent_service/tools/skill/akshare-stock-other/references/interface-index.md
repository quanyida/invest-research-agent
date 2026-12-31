# 股票数据-其他：接口索引（15 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_rank_cxg_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L54) | 同花顺-数据中心-技术选股-创新高 | 创新高；序号、股票代码、股票简称、涨跌幅、换手率 |
| [`stock_rank_cxd_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L111) | 同花顺-数据中心-技术选股-创新低 | 创新低；序号、股票代码、股票简称、涨跌幅、换手率 |
| [`stock_rank_lxsz_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L168) | 同花顺-数据中心-技术选股-连续上涨 | 连续上涨；序号、股票代码、股票简称、收盘价、最高价 |
| [`stock_rank_lxxd_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L226) | 同花顺-数据中心-技术选股-连续下跌 | 连续下跌；序号、股票代码、股票简称、收盘价、最高价 |
| [`stock_rank_cxfl_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L285) | 同花顺-数据中心-技术选股-持续放量 | 持续放量；序号、股票代码、股票简称、涨跌幅、最新价 |
| [`stock_rank_cxsl_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L344) | 同花顺-数据中心-技术选股-持续缩量 | 持续缩量；序号、股票代码、股票简称、涨跌幅、最新价 |
| [`stock_rank_xstp_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L403) | 同花顺-数据中心-技术选股-向上突破 | 向上突破；序号、股票代码、股票简称、最新价、成交额 |
| [`stock_rank_xxtp_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L460) | 同花顺-数据中心-技术选股-向下突破 | 向下突破；序号、股票代码、股票简称、最新价、成交额 |
| [`stock_rank_ljqs_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L517) | 同花顺-数据中心-技术选股-量价齐升 | 量价齐升；序号、股票代码、股票简称、最新价、量价齐升天数 |
| [`stock_rank_ljqd_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L574) | 同花顺-数据中心-技术选股-量价齐跌 | 量价齐跌；序号、股票代码、股票简称、最新价、量价齐跌天数 |
| [`stock_rank_xzjp_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L631) | 同花顺-数据中心-技术选股-险资举牌 | 险资举牌；序号、举牌公告日、股票代码、股票简称、现价 |
| [`stock_esg_msci_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L728) | 新浪财经-ESG评级中心-ESG评级-MSCI | MSCI；股票代码、ESG评分、环境总评、社会责任总评、治理总评 |
| [`stock_esg_rft_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L784) | 新浪财经-ESG评级中心-ESG评级-路孚特 | 路孚特；股票代码、ESG评分、ESG评分日期、环境总评、环境总评日期 |
| [`stock_esg_zd_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L846) | 新浪财经-ESG评级中心-ESG评级-秩鼎 | 秩鼎；股票代码、ESG评分、环境总评、社会责任总评、治理总评 |
| [`stock_esg_hz_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_other.md#L901) | 新浪财经-ESG评级中心-ESG评级-华证指数 | 华证指数；日期、股票代码、交易市场、股票名称、ESG评分 |
