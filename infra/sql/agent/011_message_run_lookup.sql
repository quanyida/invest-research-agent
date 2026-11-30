begin;

create index if not exists chat_runs_latest_message_idx
  on chat_runs (tenant_id, user_id, message_id, created_at desc, id desc);

commit;
