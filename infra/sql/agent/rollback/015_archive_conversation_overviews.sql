alter table conversation_summary_overviews_legacy rename to conversation_summary_overviews;
grant select, insert, update, delete on table conversation_summary_overviews to invest_agent;
