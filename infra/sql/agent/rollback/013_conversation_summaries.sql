-- Stop new workers and deploy the old app before rollback. Derived summaries
-- can be regenerated from API history; no raw history is changed.
begin;
drop trigger if exists queue_conversation_summary on run_results;
drop function if exists queue_conversation_summary();
drop table if exists conversation_summary_jobs;
drop table if exists conversation_summary_overviews;
drop table if exists conversation_summary_segments;
delete from schema_migrations where filename = '013_conversation_summaries.sql';
commit;
