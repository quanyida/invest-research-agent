# 股票数据-研报、预测与资讯：取数与口径指南

1. 区分研究主体、机构、报告发布日期、预测期间和数据更新日；目标价及盈利预测须标记机构和成立假设，不同发布日期不能混加。
2. 机构评级、目标价、券商观点、发行人公告和新闻正文各有不同证据权重；预测不等于公司指引或已实现财务数据。
3. 结构化研报目录/公告链接仅为发现线索。用中台 search_research_reports/search_disclosures 查找，按真实 reference_id download_document；用 grep_document 定位，read_document 读原文；不猜 URL/页码。
4. 多份报告保留独立文档、原始日期、Evidence ID、页码；引用来源实际内容而非下载状态。
5. 财经资讯发布时间与事件时间可能不同；全球消息确认时区、市场及对象。无网页/正文时只据读取信息限定结论。
6. 例：stock_research_report_em、stock_profit_forecast_em、stock_institute_recommend_detail、stock_target_price_js、stock_news_em；返回链接不替代原文。

完整接口契约使用当前已注册 Tool Schema 或中台目录。引用实际 Evidence；未知口径明确说明。
