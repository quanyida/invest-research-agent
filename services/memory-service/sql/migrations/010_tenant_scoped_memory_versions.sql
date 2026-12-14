-- Scope immutable memory version numbers by tenant/user/logical key.
-- Review duplicates before applying; this migration intentionally never deletes data.
DO $$
DECLARE duplicate_count bigint;
BEGIN
  IF EXISTS (SELECT 1 FROM memory_items_v3 WHERE nullif(trim(tenant_id),'') IS NULL)
     OR EXISTS (SELECT 1 FROM memory_events_v3 WHERE nullif(trim(tenant_id),'') IS NULL) THEN
    RAISE EXCEPTION 'Resolve missing tenant ownership in memory items/events before migration';
  END IF;
  SELECT count(*) INTO duplicate_count FROM (
    SELECT tenant_id,user_id,logical_key,version FROM memory_items_v3
    GROUP BY tenant_id,user_id,logical_key,version HAVING count(*) > 1
  ) d;
  IF duplicate_count > 0 THEN
    RAISE EXCEPTION 'memory_items_v3 has tenant/user/logical_key/version duplicates; resolve before migration';
  END IF;
END $$;

ALTER TABLE memory_items_v3 ALTER COLUMN tenant_id SET NOT NULL;
ALTER TABLE memory_events_v3 ALTER COLUMN tenant_id SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_memory_events_scope_key ON memory_events_v3(tenant_id,user_id,event_key);
ALTER TABLE memory_events_v3 DROP CONSTRAINT IF EXISTS memory_events_v3_event_key_key;
ALTER TABLE memory_items_v3 DROP CONSTRAINT IF EXISTS memory_items_v3_user_id_logical_key_version_key;
CREATE UNIQUE INDEX IF NOT EXISTS uq_memory_items_tenant_user_key_version
  ON memory_items_v3(tenant_id,user_id,logical_key,version);

CREATE INDEX IF NOT EXISTS ix_mem_events_user_tenant_id
  ON memory_events_v3(tenant_id,user_id,event_id);
INSERT INTO memory_v3_schema_version(version) VALUES (10) ON CONFLICT DO NOTHING;
