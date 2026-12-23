-- Keep old data for a rollback; runtime no longer reads or updates it.
alter table conversation_summary_overviews rename to conversation_summary_overviews_legacy;
revoke all on table conversation_summary_overviews_legacy from invest_agent;
