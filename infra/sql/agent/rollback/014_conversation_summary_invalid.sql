begin;
drop table if exists conversation_summary_invalid;
delete from schema_migrations where filename = '014_conversation_summary_invalid.sql';
commit;
