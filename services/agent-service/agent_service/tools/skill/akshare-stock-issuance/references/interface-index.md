# 股票数据-发行、上市与分红：接口索引（43 个）

由金融数据中台锁定目录生成。AKShare 1.21.1；[官方文档](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md)。
接口的用途来自官方目录；字段仅列出目录已声明的示例，不代表完整字段或变体契约。
用接口名或明确的数据需求调用 discover_financial_tools；是否能注册以运行时契约核验为准。
若目录存在但未通过契约核验，不能直接调用；完整参数以当前已注册 Tool Schema 或受控目录说明为准。

| 官方接口 | 用途（目录说明） | 官方数据能力 / 字段示例（非完整契约） |
|---|---|---|
| [`stock_gsrl_gsdt_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L8) | 东方财富网-数据中心-股市日历-公司动态 | 公司动态；序号、代码、简称、事件类型、具体事项 |
| [`stock_tfp_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L63) | 东方财富网-数据中心-特色数据-停复牌信息 | 停复牌信息；序号、代码、停牌时间、停牌截止时间、停牌期限 |
| [`stock_calendar_suspend_baidu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L147) | 百度股市通-交易提醒-停复牌 | 停复牌；股票代码、股票简称、交易所代码、停牌时间、复牌时间 |
| [`stock_calendar_dividend_baidu`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L205) | 百度股市通-交易提醒-分红派息 | 分红派息；股票代码、除权日、分红、送股、转增 |
| [`stock_dxsyl_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L269) | 东方财富网-数据中心-新股申购-打新收益率 | 打新收益率；序号、股票代码、股票简称、发行价、最新价 |
| [`stock_xgsglb_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L335) | 东方财富网-数据中心-新股数据-新股申购-新股申购与中签查询 | 新股申购与中签；字段以真实返回和契约为准 |
| [`stock_ipo_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L462) | 同花顺-数据中心-新股申购与中签 | 新股申购与中签-同花顺；股票代码、股票简称、申购代码、发行总数（万股）、网上发行（万股） |
| [`stock_ipo_hk_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L568) | 同花顺-数据中心-新股申购与中签-港股 | 新股申购与中签-港股-同花顺；股票代码、股票简称、申购代码、发行总数（万股）、网上发行（万股） |
| [`stock_fhps_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L626) | 东方财富-数据中心-年报季报-分红配送 | 分红配送-东财；代码、送转股份-送转总比例、送转股份-送转比例、送转股份-转股比例、现金分红-现金分红比例 |
| [`stock_fhps_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L693) | 东方财富网-数据中心-分红送配-分红送配详情 | 分红配送详情-东财；报告期、业绩披露日期、送转股份-送转总比例、送转股份-送股比例、送转股份-转股比例 |
| [`stock_fhps_detail_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L760) | 同花顺-分红情况 | 分红情况-同花顺；报告期、董事会日期、股东大会预案公告日期、实施公告日、分红方案说明 |
| [`stock_hk_fhpx_detail_ths`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L825) | 同花顺-港股-分红派息 | 分红配送详情-港股-同花顺；公告日期、方案、除净日、派息日、过户日期起止日-起始 |
| [`stock_history_dividend`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L885) | 新浪财经-发行与分配-历史分红 | 历史分红；代码、上市日期、累计股息、年均股息、分红次数 |
| [`stock_history_dividend_detail`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L942) | 新浪财经-发行与分配-分红配股 | 分红配股；字段以真实返回和契约为准 |
| [`stock_dividend_cninfo`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1145) | 巨潮资讯-个股-历史分红 | 历史分红；实施方案公告日期、送股比例、转增比例、派息比例、股权登记日 |
| [`stock_ipo_info`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1221) | 新浪财经-发行与分配-新股发行 | 新股发行；item、value |
| [`stock_ipo_review_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1277) | 东方财富网-数据中心-新股申购-新股上会信息 | 新股上会信息；序号、企业名称、股票简称、股票代码、上市板块 |
| [`stock_ipo_tutor_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1339) | 东方财富网-数据中心-新股申购-IPO辅导信息 | IPO辅导信息；序号、企业名称、辅导机构、辅导状态、报告类型 |
| [`stock_add_stock`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1396) | 新浪财经-发行与分配-增发 | 股票增发；公告日期、发行方式、发行价格、实际公司募集资金总额、发行费用总额 |
| [`stock_restricted_release_queue_sina`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1444) | 新浪财经-发行分配-限售解禁 | 个股限售解禁-新浪；代码、解禁日期、解禁数量、解禁股流通市值、上市批次 |
| [`stock_restricted_release_summary_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1496) | 东方财富网-数据中心-特色数据-限售股解禁 | 限售股解禁；序号、解禁时间、当日解禁股票家数、解禁数量、实际解禁数量 |
| [`stock_restricted_release_detail_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1567) | 东方财富网-数据中心-限售股解禁-解禁详情一览 | 限售股解禁详情；序号、股票代码、股票简称、解禁时间、限售股类型 |
| [`stock_restricted_release_queue_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1632) | 东方财富网-数据中心-个股限售解禁-解禁批次 | 解禁批次；序号、解禁时间、解禁股东数、解禁数量、实际解禁数量 |
| [`stock_restricted_release_stockholder_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1687) | 东方财富网-数据中心-个股限售解禁-解禁股东 | 解禁股东；序号、股东名称、解禁数量、实际解禁数量、解禁市值 |
| [`stock_info_a_code_name`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1736) | 沪深京 A 股股票代码和股票简称数据 | 股票列表-A股；code、name |
| [`stock_info_sh_name_code`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1786) | 上海证券交易所股票代码和简称数据 | 股票列表-上证；证券代码、证券简称、证券全称、公司简称、公司全称 |
| [`stock_info_sz_name_code`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1841) | 深圳证券交易所股票代码和股票简称数据 | 股票列表-深证；板块、A股代码、A股简称、A股上市日期、A股总股本；文档线索需读取原文 |
| [`stock_info_bj_name_code`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1897) | 北京证券交易所股票代码和简称数据 | 股票列表-北证；证券代码、证券简称、总股本、流通股本、上市日期 |
| [`stock_info_sz_delist`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L1954) | 深圳证券交易所终止/暂停上市股票 | 终止/暂停上市-深证；证券代码、证券简称、上市日期、终止上市日期；文档线索需读取原文 |
| [`stock_info_sh_delist`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2007) | 上海证券交易所暂停/终止上市股票 | 暂停/终止上市-上证；公司代码、公司简称、上市日期、暂停上市日期 |
| [`stock_info_change_name`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2060) | 新浪财经-股票曾用名 | 股票更名；index、name |
| [`stock_info_sz_change_name`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2106) | 深圳证券交易所-市场数据-股票数据-名称变更 | 名称变更-深证；变更日期、证券代码、证券简称、变更前全称、变更后全称；文档线索需读取原文 |
| [`stock_ipo_declare_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2160) | 东方财富网-数据中心-新股申购-首发申报信息-首发申报企业信息 | 首发申报信息；序号、企业名称、最新状态、注册地、保荐机构；文档线索需读取原文 |
| [`stock_register_all_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2220) | 东方财富网-数据中心-新股数据-IPO审核信息-全部 | 全部；序号、企业名称、最新状态、注册地、行业；文档线索需读取原文 |
| [`stock_register_kcb`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2281) | 东方财富网-数据中心-新股数据-IPO审核信息-科创板 | 科创板；序号、企业名称、最新状态、注册地、行业；文档线索需读取原文 |
| [`stock_register_cyb`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2366) | 东方财富网-数据中心-新股数据-IPO审核信息-创业板 | 创业板；序号、企业名称、最新状态、注册地、行业；文档线索需读取原文 |
| [`stock_register_sh`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2451) | 东方财富网-数据中心-新股数据-IPO审核信息-上海主板 | 上海主板；序号、企业名称、最新状态、注册地、行业；文档线索需读取原文 |
| [`stock_register_sz`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2536) | 东方财富网-数据中心-新股数据-IPO审核信息-深圳主板 | 深圳主板；序号、企业名称、最新状态、注册地、行业；文档线索需读取原文 |
| [`stock_register_bj`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2621) | 东方财富网-数据中心-新股数据-IPO审核信息-北交所 | 北交所；序号、企业名称、最新状态、注册地、行业；文档线索需读取原文 |
| [`stock_register_db`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2706) | 东方财富网-数据中心-新股数据-注册制审核-达标企业，即财务指标达到上市标准的新三板挂牌企业 | 达标企业；序号、企业名称、证券代码、证券简称、经营范围 |
| [`stock_qbzf_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2770) | 东方财富网-数据中心-新股数据-增发-全部增发 | 增发；股票代码、股票简称、增发代码、发行方式、发行总数 |
| [`stock_pg_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2830) | 东方财富网-数据中心-新股数据-配股 | 配股；股票代码、股票简称、配售代码、配股数量、配股比例 |
| [`stock_repurchase_em`](https://github.com/akfamily/akshare/blob/ab8af016925ab9aa0b02f366ac706e775cfa61b2/docs/data/stock/stock_issue.md#L2892) | 东方财富网-数据中心-股票回购-股票回购数据 | 股票回购数据；序号、股票代码、股票简称、最新价、计划回购价格区间 |
