# 股票数据-估值与市场指标：接口索引（20 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_a_gxl_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L8) | 乐咕乐股-股息率-A 股股息率 | A 股股息率；日期、股息率 |
| [`stock_hk_gxl_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L59) | 乐咕乐股-股息率-恒生指数股息率 | 恒生指数股息率；日期、股息率 |
| [`stock_a_congestion_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L110) | 乐咕乐股-大盘拥挤度 | 大盘拥挤度；date、close、congestion |
| [`stock_ebs_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L162) | 乐咕乐股-股债利差；沪深 300 的股债利差及其近 30 个月（2.5 年）的均线。上游自 2026 年 12 月起不再返回均线，均线由本接口按乐咕乐股网页的算法计算：取当日往前 30 个月（含边界日）至当日的股债利差求算术平均，保留 6 位小数，不足 30 个月时用已有的数据求平均 | 股债利差；日期、沪深300指数、股债利差、股债利差均线 |
| [`stock_buffett_index_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L216) | 乐估乐股-底部研究-巴菲特指标 | 巴菲特指标；日期、收盘价、总市值、GDP |
| [`stock_a_ttm_lyr`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L269) | 乐咕乐股-A 股等权重市盈率与中位数市盈率 | A 股等权重与中位数市盈率；date、middlePETTM、averagePETTM、middlePELYR、averagePELYR |
| [`stock_a_all_pb`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L332) | 乐咕乐股-A 股等权重与中位数市净率 | A 股等权重与中位数市净率；date、middlePB、equalWeightAveragePB、close、quantileInAllHistoryMiddlePB |
| [`stock_market_pe_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L389) | 乐咕乐股-主板市盈率 | 主板市盈率；字段以真实返回和契约为准 |
| [`stock_index_pe_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L476) | 乐咕乐股-指数市盈率 | 指数市盈率；日期、指数、等权静态市盈率、静态市盈率、静态市盈率中位数 |
| [`stock_market_pb_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L533) | 乐咕乐股-主板市净率 | 主板市净率；日期、指数、市净率、等权市净率、市净率中位数 |
| [`stock_index_pb_lg`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L587) | 乐咕乐股-指数市净率 | 指数市净率；日期、指数、市净率、等权市净率、市净率中位数 |
| [`stock_zh_valuation_baidu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L641) | 百度股市通-A 股-财务报表-估值数据 | A 股估值指标；date、value |
| [`stock_value_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L694) | 东方财富网-数据中心-估值分析-每日互动-每日互动-估值分析 | 个股估值；数据日期、当日收盘价、当日涨跌幅、总市值、流通市值 |
| [`stock_zh_vote_baidu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L756) | 百度股市通- A 股或指数-股评-投票 | 涨跌投票；周期、看涨、看跌、看涨比例、看跌比例 |
| [`stock_hk_indicator_eniu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L805) | 亿牛网-港股个股指标：市盈率，市净率，股息率，ROE，市值 | 港股个股指标；字段以真实返回和契约为准 |
| [`stock_hk_valuation_baidu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L855) | 百度股市通-港股-财务报表-估值数据 | 港股估值指标；date、value |
| [`stock_us_valuation_baidu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L908) | 百度股市通-美股-财务报表-估值数据 | 美股估值指标；date、value |
| [`stock_a_high_low_statistics`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L961) | 不同市场的创新高和新低的股票数量 | 创新高和新低的股票数量；date、close、high20、low20、high60 |
| [`stock_a_below_net_asset_statistics`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L1018) | 乐咕乐股-A 股破净股统计数据 | 破净股统计；字段以真实返回和契约为准 |
| [`stock_market_activity_legu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_valuation.md#L1112) | 乐咕乐股网-赚钱效应分析数据 | 赚钱效应分析；item、value |
