begin;
alter table messages no force row level security;
update messages
set status = meta->>'legacy_status_003', meta = meta - 'legacy_status_003'
where meta ? 'legacy_status_003';
alter table messages force row level security;
delete from schema_migrations where filename = '013_answer_quality.sql';
commit;
