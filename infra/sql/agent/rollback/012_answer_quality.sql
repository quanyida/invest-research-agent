begin;
alter table run_results no force row level security;
update run_results
set status = meta->>'legacy_status_003', meta = meta - 'legacy_status_003'
where meta ? 'legacy_status_003';
alter table run_results force row level security;
delete from schema_migrations where filename = '012_answer_quality.sql';
commit;
