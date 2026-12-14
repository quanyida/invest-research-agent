-- Scope knowledge node identities by tenant as well as user.
-- Existing duplicates must be reviewed before applying this migration.
DO $$
DECLARE duplicate_count bigint;
DECLARE null_tenant_count bigint;
BEGIN
  SELECT count(*) INTO null_tenant_count FROM knowledge_nodes_v3 WHERE tenant_id IS NULL;
  IF null_tenant_count > 0 THEN
    RAISE EXCEPTION 'knowledge_nodes_v3 has % rows with NULL tenant_id; assign tenant ownership before migration', null_tenant_count;
  END IF;
  SELECT count(*) INTO duplicate_count FROM (
    SELECT tenant_id,user_id,node_key FROM knowledge_nodes_v3
    GROUP BY tenant_id,user_id,node_key HAVING count(*) > 1
  ) d;
  IF duplicate_count > 0 THEN
    RAISE EXCEPTION 'knowledge_nodes_v3 has tenant/user/node_key duplicates; resolve before migration';
  END IF;
END $$;

ALTER TABLE knowledge_nodes_v3 DROP CONSTRAINT IF EXISTS knowledge_nodes_v3_user_id_node_key_key;
ALTER TABLE knowledge_nodes_v3 ALTER COLUMN tenant_id SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_knowledge_nodes_tenant_user_key
  ON knowledge_nodes_v3(tenant_id,user_id,node_key);
INSERT INTO memory_v3_schema_version(version) VALUES (8) ON CONFLICT DO NOTHING;
