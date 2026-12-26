-- Stop the new workers before rollback. Archive pending events before destructive cleanup.
begin;
create trigger queue_conversation_summary after insert or update of status, answer on run_results
    for each row execute function queue_conversation_summary();
drop table event_consumptions;
drop table outbox_events;
delete from schema_migrations where filename = '016_run_completed_outbox.sql';
commit;
