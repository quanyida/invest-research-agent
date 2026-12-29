# AKShare 独立工具分组台账

固定目录生成；每个接口只属于一个主组。共 392 个。

| 组 | 接口数量 | 用途 |
|---|---:|---|
| `stock_quote` | 45 | 个股和指数的实时、分钟及历史行情、价格与成交量。 |
| `stock_financial_statement` | 22 | 利润表、资产负债表、现金流量表、报告期业绩及相关报表。 |
| `stock_financial_indicator` | 32 | 财务比率、财务分析、业绩预测和分红数据。 |
| `stock_valuation` | 19 | 个股或指数估值，含市盈率、市净率、市值与股息率。 |
| `stock_flow` | 24 | 个股和板块的实时或历史资金流、沪深港通资金。 |
| `stock_holder` | 56 | 股东、持股变动、股东人数及机构持仓。 |
| `stock_board` | 17 | 行业、概念、板块清单及实时、分钟或历史行情。 |
| `stock_announcement` | 8 | 公告、披露及报告时间；仅返回线索时需用文档工具查原文。 |
| `stock_research` | 7 | 研究报告、机构评级、分析师数据与研报线索。 |
| `stock_company` | 33 | 公司资料、主营业务、企业事件、投资者关系和 ESG。 |
| `stock_market_events` | 61 | 市场异动、龙虎榜、融资融券、大宗交易、市场热度与关注度。 |
| `stock_market_statistics` | 31 | 市场统计、交易所参考数据和汇率。 |
| `stock_issuance` | 25 | IPO、新股申购与发行、上市、再融资和配售。 |
| `stock_other` | 12 | 新闻参考及暂未明确分类的接口，请按接口说明确认用途。 |

## stock_quote（45）

- `stock_bid_ask_em`
- `stock_bj_a_spot_em`
- `stock_cy_a_spot_em`
- `stock_hk_famous_spot_em`
- `stock_hk_hist_em`
- `stock_hk_hist_min_em`
- `stock_hk_hist_sina`
- `stock_hk_main_board_spot_em`
- `stock_hk_spot_em`
- `stock_hk_spot_sina`
- `stock_hsgt_sh_hk_spot_em`
- `stock_individual_spot_xq`
- `stock_intraday_em`
- `stock_intraday_sina`
- `stock_kc_a_spot_em`
- `stock_new_a_spot_em`
- `stock_sh_a_spot_em`
- `stock_sz_a_spot_em`
- `stock_us_famous_spot_em`
- `stock_us_hist_em`
- `stock_us_hist_min_em`
- `stock_us_hist_sina`
- `stock_us_pink_spot_em`
- `stock_us_spot_em`
- `stock_us_spot_sina`
- `stock_zh_a_cdr_hist_sina`
- `stock_zh_a_hist_em`
- `stock_zh_a_hist_min_em`
- `stock_zh_a_hist_min_sina`
- `stock_zh_a_hist_pre_min_em`
- `stock_zh_a_hist_sina`
- `stock_zh_a_hist_tx`
- `stock_zh_a_spot_em`
- `stock_zh_a_spot_sina`
- `stock_zh_a_spot_tx`
- `stock_zh_a_tick_tx`
- `stock_zh_ah_daily_tx`
- `stock_zh_ah_spot_em`
- `stock_zh_ah_spot_tx`
- `stock_zh_b_hist_min_sina`
- `stock_zh_b_hist_sina`
- `stock_zh_b_spot_em`
- `stock_zh_b_spot_sina`
- `stock_zh_kcb_hist_sina`
- `stock_zh_kcb_spot_sina`

## stock_financial_statement（22）

- `stock_balance_sheet_by_report_delisted_em`
- `stock_balance_sheet_by_report_em`
- `stock_balance_sheet_by_yearly_em`
- `stock_balance_sheet_ths`
- `stock_cash_flow_sheet_by_quarterly_em`
- `stock_cash_flow_sheet_by_report_delisted_em`
- `stock_cash_flow_sheet_by_report_em`
- `stock_cash_flow_sheet_by_yearly_em`
- `stock_cash_flow_sheet_ths`
- `stock_financial_hk_report_em`
- `stock_financial_report_sina`
- `stock_financial_us_report_em`
- `stock_lrb_em`
- `stock_profit_sheet_by_quarterly_em`
- `stock_profit_sheet_by_report_delisted_em`
- `stock_profit_sheet_by_report_em`
- `stock_profit_sheet_by_yearly_em`
- `stock_profit_sheet_ths`
- `stock_xjll_em`
- `stock_yjbb_em`
- `stock_zcfz_bj_em`
- `stock_zcfz_em`

## stock_financial_indicator（32）

- `stock_calendar_dividend_baidu`
- `stock_dividend_cninfo`
- `stock_fhps_detail_em`
- `stock_fhps_detail_ths`
- `stock_fhps_em`
- `stock_financial_abstract`
- `stock_financial_analysis_indicator`
- `stock_financial_analysis_indicator_em`
- `stock_financial_hk_analysis_indicator_em`
- `stock_financial_key_indicator_ths`
- `stock_financial_us_analysis_indicator_em`
- `stock_history_dividend`
- `stock_hk_dividend_payout_em`
- `stock_hk_fhpx_detail_ths`
- `stock_hk_financial_indicator_em`
- `stock_hk_growth_comparison_em`
- `stock_hk_profit_forecast_et`
- `stock_profit_forecast_em`
- `stock_profit_forecast_ths`
- `stock_qsjy_em`
- `stock_rating_forecast_cninfo`
- `stock_sy_em`
- `stock_sy_hy_em`
- `stock_sy_jz_em`
- `stock_sy_profile_em`
- `stock_sy_yq_em`
- `stock_target_price_js`
- `stock_yjkb_em`
- `stock_yjyg_em`
- `stock_zh_dupont_comparison_em`
- `stock_zh_growth_comparison_em`
- `stock_zygc_em`

## stock_valuation（19）

- `stock_a_all_pb`
- `stock_a_below_net_asset_statistics`
- `stock_a_gxl_lg`
- `stock_a_ttm_lyr`
- `stock_buffett_index_lg`
- `stock_ebs_lg`
- `stock_hk_gxl_lg`
- `stock_hk_indicator_eniu`
- `stock_hk_valuation_baidu`
- `stock_hk_valuation_comparison_em`
- `stock_index_pb_lg`
- `stock_index_pe_lg`
- `stock_industry_pe_ratio_cninfo`
- `stock_market_pb_lg`
- `stock_market_pe_lg`
- `stock_us_valuation_baidu`
- `stock_value_em`
- `stock_zh_valuation_baidu`
- `stock_zh_valuation_comparison_em`

## stock_flow（24）

- `stock_fund_flow_concept_hist_em`
- `stock_fund_flow_concept_ths`
- `stock_fund_flow_individual_hist_em`
- `stock_fund_flow_individual_rank_em`
- `stock_fund_flow_individual_ths`
- `stock_fund_flow_industry_ths`
- `stock_fund_flow_main_em`
- `stock_fund_flow_market_em`
- `stock_fund_flow_sector_hist_em`
- `stock_fund_flow_sector_rank_em`
- `stock_fund_flow_sector_summary_em`
- `stock_hsgt_fund_flow_summary_em`
- `stock_hsgt_fund_min_em`
- `stock_hsgt_hist_em`
- `stock_margin_account_info`
- `stock_margin_bse`
- `stock_margin_detail_bse`
- `stock_margin_detail_sse`
- `stock_margin_detail_szse`
- `stock_margin_sse`
- `stock_margin_sse_js`
- `stock_margin_szse`
- `stock_margin_szse_js`
- `stock_margin_underlying_info_szse`

## stock_holder（56）

- `stock_cg_equity_mortgage_cninfo`
- `stock_circulate_stock_holder`
- `stock_fund_stock_holder`
- `stock_gddh_em`
- `stock_gdfx_free_holding_analyse_em`
- `stock_gdfx_free_holding_change_em`
- `stock_gdfx_free_holding_detail_em`
- `stock_gdfx_free_holding_statistics_em`
- `stock_gdfx_free_holding_teamwork_em`
- `stock_gdfx_free_top_10_em`
- `stock_gdfx_holding_analyse_em`
- `stock_gdfx_holding_change_em`
- `stock_gdfx_holding_detail_em`
- `stock_gdfx_holding_statistics_em`
- `stock_gdfx_holding_teamwork_em`
- `stock_gdfx_top_10_em`
- `stock_ggcg_em`
- `stock_gpzy_distribute_statistics_bank_em`
- `stock_gpzy_distribute_statistics_company_em`
- `stock_gpzy_individual_pledge_ratio_detail_em`
- `stock_gpzy_industry_data_em`
- `stock_gpzy_pledge_ratio_chinaclear`
- `stock_gpzy_pledge_ratio_detail_em`
- `stock_gpzy_pledge_ratio_em`
- `stock_gpzy_profile_em`
- `stock_hold_control_cninfo`
- `stock_hold_management_detail_cninfo`
- `stock_hold_management_detail_em`
- `stock_hold_management_person_em`
- `stock_hold_num_cninfo`
- `stock_hsgt_individual_detail_em`
- `stock_hsgt_individual_em`
- `stock_hsgt_institution_statistics_em`
- `stock_hsgt_stock_statistics_em`
- `stock_inner_trade_xq`
- `stock_institute_hold`
- `stock_institute_hold_detail`
- `stock_main_stock_holder`
- `stock_management_change_ths`
- `stock_report_fund_hold`
- `stock_report_fund_hold_detail`
- `stock_restricted_release_detail_em`
- `stock_restricted_release_queue_em`
- `stock_restricted_release_queue_sina`
- `stock_restricted_release_stockholder_em`
- `stock_restricted_release_summary_em`
- `stock_share_change_all_cninfo`
- `stock_share_change_cninfo`
- `stock_share_hold_change_bse`
- `stock_share_hold_change_sse`
- `stock_share_hold_change_szse`
- `stock_shareholder_change_ths`
- `stock_yzxdr_em`
- `stock_zh_a_gbjg_em`
- `stock_zh_a_gdhs`
- `stock_zh_a_gdhs_detail_em`

## stock_board（17）

- `stock_board_concept_cons_em`
- `stock_board_concept_hist_em`
- `stock_board_concept_hist_min_em`
- `stock_board_concept_index_ths`
- `stock_board_concept_name_em`
- `stock_board_concept_spot_em`
- `stock_board_industry_cons_em`
- `stock_board_industry_hist_em`
- `stock_board_industry_hist_min_em`
- `stock_board_industry_index_ths`
- `stock_board_industry_info_ths`
- `stock_board_industry_name_em`
- `stock_board_industry_spot_em`
- `stock_board_industry_summary_ths`
- `stock_classify_sina`
- `stock_sector_detail`
- `stock_sector_spot`

## stock_announcement（8）

- `stock_calendar_report_baidu`
- `stock_individual_notice_report`
- `stock_notice_report`
- `stock_report_disclosure`
- `stock_yysj_em`
- `stock_zh_a_disclosure_relation_cninfo`
- `stock_zh_a_disclosure_report_cninfo`
- `stock_zh_kcb_report_em`

## stock_research（7）

- `stock_analyst_detail_em`
- `stock_analyst_rank_em`
- `stock_institute_recommend`
- `stock_institute_recommend_detail`
- `stock_jgdy_detail_em`
- `stock_jgdy_tj_em`
- `stock_research_report_em`

## stock_company（33）

- `stock_board_concept_info_ths`
- `stock_board_concept_name_ths`
- `stock_board_industry_name_ths`
- `stock_cg_guarantee_cninfo`
- `stock_cg_lawsuit_cninfo`
- `stock_esg_hz_sina`
- `stock_esg_msci_sina`
- `stock_esg_rft_sina`
- `stock_esg_zd_sina`
- `stock_hk_company_profile_em`
- `stock_hk_security_profile_em`
- `stock_individual_basic_info_hk_xq`
- `stock_individual_basic_info_us_xq`
- `stock_individual_basic_info_xq`
- `stock_individual_info_em`
- `stock_industry_category_cninfo`
- `stock_industry_change_cninfo`
- `stock_industry_clf_hist_sw`
- `stock_info_a_code_name`
- `stock_info_bj_name_code`
- `stock_info_change_name`
- `stock_info_sh_name_code`
- `stock_info_sz_change_name`
- `stock_info_sz_name_code`
- `stock_irm_ans_cninfo`
- `stock_irm_cninfo`
- `stock_profile_cninfo`
- `stock_repurchase_em`
- `stock_sns_sseinfo`
- `stock_us_name_sina`
- `stock_zdhtmx_em`
- `stock_zh_ah_name_tx`
- `stock_zyjs_ths`

## stock_market_events（61）

- `stock_board_change_em`
- `stock_calendar_suspend_baidu`
- `stock_changes_em`
- `stock_comment_detail_scrd_desire_em`
- `stock_comment_detail_scrd_focus_em`
- `stock_comment_detail_zhpj_lspf_em`
- `stock_comment_detail_zlkp_jgcyd_em`
- `stock_comment_em`
- `stock_dzjy_detail_em`
- `stock_dzjy_hygtj`
- `stock_dzjy_hyyybtj`
- `stock_dzjy_mrmx`
- `stock_dzjy_mrtj`
- `stock_dzjy_sctj`
- `stock_dzjy_yybph`
- `stock_fund_flow_big_deal_ths`
- `stock_hk_hot_rank_detail_em`
- `stock_hk_hot_rank_detail_realtime_em`
- `stock_hk_hot_rank_em`
- `stock_hk_hot_rank_latest_em`
- `stock_hot_deal_xq`
- `stock_hot_follow_xq`
- `stock_hot_keyword_em`
- `stock_hot_rank_detail_em`
- `stock_hot_rank_detail_realtime_em`
- `stock_hot_rank_em`
- `stock_hot_rank_latest_em`
- `stock_hot_rank_relate_em`
- `stock_hot_search_baidu`
- `stock_hot_tweet_xq`
- `stock_hot_up_em`
- `stock_info_sh_delist`
- `stock_info_sz_delist`
- `stock_lh_yyb_capital`
- `stock_lh_yyb_control`
- `stock_lh_yyb_most`
- `stock_lhb_detail_daily_sina`
- `stock_lhb_detail_em`
- `stock_lhb_ggtj_sina`
- `stock_lhb_hyyyb_em`
- `stock_lhb_jgmmtj_em`
- `stock_lhb_jgmx_sina`
- `stock_lhb_jgstatistic_em`
- `stock_lhb_jgzz_sina`
- `stock_lhb_stock_detail_date_em`
- `stock_lhb_stock_detail_em`
- `stock_lhb_stock_statistic_em`
- `stock_lhb_traderstatistic_em`
- `stock_lhb_yyb_detail_em`
- `stock_lhb_yybph_em`
- `stock_lhb_yytj_sina`
- `stock_tfp_em`
- `stock_zh_a_st_em`
- `stock_zh_a_stop_em`
- `stock_zh_vote_baidu`
- `stock_zt_pool_dtgc_em`
- `stock_zt_pool_em`
- `stock_zt_pool_previous_em`
- `stock_zt_pool_strong_em`
- `stock_zt_pool_sub_new_em`
- `stock_zt_pool_zbgc_em`

## stock_market_statistics（31）

- `stock_a_congestion_lg`
- `stock_a_high_low_statistics`
- `stock_account_statistics_em`
- `stock_area_summary_szse`
- `stock_cyq_em`
- `stock_deal_daily_sse`
- `stock_hk_ggt_components_em`
- `stock_hk_scale_comparison_em`
- `stock_margin_ratio_pa`
- `stock_margin_underlying_info_bse`
- `stock_market_activity_legu`
- `stock_rank_cxd_ths`
- `stock_rank_cxfl_ths`
- `stock_rank_cxg_ths`
- `stock_rank_cxsl_ths`
- `stock_rank_ljqd_ths`
- `stock_rank_ljqs_ths`
- `stock_rank_lxsz_ths`
- `stock_rank_lxxd_ths`
- `stock_rank_xstp_ths`
- `stock_rank_xxtp_ths`
- `stock_rank_xzjp_ths`
- `stock_sector_summary_szse`
- `stock_sgt_reference_exchange_rate_sse`
- `stock_sgt_reference_exchange_rate_szse`
- `stock_sgt_settlement_exchange_rate_sse`
- `stock_sgt_settlement_exchange_rate_szse`
- `stock_summary_sse`
- `stock_summary_szse`
- `stock_zh_ab_comparison_em`
- `stock_zh_scale_comparison_em`

## stock_issuance（25）

- `stock_add_stock`
- `stock_allotment_cninfo`
- `stock_dxsyl_em`
- `stock_history_dividend_detail`
- `stock_ipo_benefit_ths`
- `stock_ipo_declare_em`
- `stock_ipo_hk_ths`
- `stock_ipo_info`
- `stock_ipo_review_em`
- `stock_ipo_summary_cninfo`
- `stock_ipo_ths`
- `stock_ipo_tutor_em`
- `stock_new_gh_cninfo`
- `stock_new_ipo_cninfo`
- `stock_pg_em`
- `stock_qbzf_em`
- `stock_register_all_em`
- `stock_register_bj`
- `stock_register_cyb`
- `stock_register_db`
- `stock_register_kcb`
- `stock_register_sh`
- `stock_register_sz`
- `stock_xgsglb_em`
- `stock_xgsr_ths`

## stock_other（12）

- `stock_board_concept_summary_ths`
- `stock_gsrl_gsdt_em`
- `stock_news_cjzc_em`
- `stock_news_em`
- `stock_news_global_cls`
- `stock_news_global_em`
- `stock_news_global_futu`
- `stock_news_global_sina`
- `stock_news_global_ths`
- `stock_news_main_cx`
- `stock_zh_a_new`
- `stock_zh_a_new_em`
