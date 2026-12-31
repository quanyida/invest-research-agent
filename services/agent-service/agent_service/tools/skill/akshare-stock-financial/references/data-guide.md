# 股票数据-财务与主营：取数与口径指南

1. 确定证券标识、市场和公司；报告期、披露时间、数据报告日期应独立核对，不能用最新财年填旧财年。
2. 报告期累计利润表/现金流量表和单季不同；要从累计值求单季差分时使用可比期、同单位原子事实与 calculate_evidence；不凭估计。
3. 资产负债表为时点余额；合并与母公司不可混用。收入、营业利润、净利润、归母和扣非各自独立。
4. 主营构成按分产品、地区及行业口径分开，不重复加总；注意 report_date、披露日期及单位、币种。
5. 预告、快报、预测与正式披露不同；遇到空数据、变体或字段缺失，换符合口径的接口或原文核验，绝不把 null 当零。
6. 例：stock_profit_sheet_by_report_em、stock_balance_sheet_by_report_em、stock_cash_flow_sheet_by_report_em；stock_zygc_em 为主营构成。必要时用中台公告发现→下载→grep→read 定位原表，引用实际页码 Evidence。

完整接口契约使用当前已注册 Tool Schema 或中台目录。引用实际 Evidence；未知口径明确说明。
