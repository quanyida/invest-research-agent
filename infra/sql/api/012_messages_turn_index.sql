-- 记忆 Worker 按轮次增量读取历史。
--
-- 内部历史接口支持 after_turn：只返回 `meta->>'turn'` 严格大于游标的消息。
-- 单会话消息量有限，但增量查询每轮都会执行，仍给 (conversation_id, turn)
-- 一个表达式索引，避免每次都把整会话的消息扫一遍。
--
-- 兼容性：老消息若没有 meta.turn，coalesce 成 0，只会在 after_turn > 0 时被
-- 过滤；而 after_turn > 0 的前提是该会话前段已完整处理过（水位从 1 连续推进），
-- 因此不会因此永久漏读。重建路径不传 after_turn，仍然读全量。
create index if not exists messages_conversation_turn_idx
  on messages (conversation_id, (coalesce((meta ->> 'turn')::int, 0)));
