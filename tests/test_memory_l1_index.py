"""L1 transcript index contracts. Full text remains owned by API Service."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEM_DIR = ROOT / "services" / "memory-service"
if str(MEM_DIR) not in sys.path:
    sys.path.insert(0, str(MEM_DIR))

from memsvc.v3.repository import MemoryV3Repository  # noqa: E402


def test_l1_schema_is_bounded_scoped_and_does_not_store_full_message_columns():
    schema = (MEM_DIR / "sql" / "schema.sql").read_text(encoding="utf-8")
    start = schema.index("CREATE TABLE IF NOT EXISTS transcript_turns_v3")
    end = schema.index("-- L2:", start)
    table = schema[start:end]
    assert "tenant_id text NOT NULL" in table
    assert "user_id text NOT NULL" in table
    assert "request_id uuid PRIMARY KEY" in table
    assert "index_text text NOT NULL" in table
    assert "content text" not in table
    assert "content text" not in table


def test_transcript_search_binds_both_identity_scopes_and_optional_conversation(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    store = MagicMock()
    conn = store._pool.acquire.return_value.__aenter__.return_value
    conn.cursor = MagicMock()
    cur = conn.cursor.return_value.__aenter__.return_value
    cur.fetchall = AsyncMock(return_value=[])
    repo = MemoryV3Repository(store)
    asyncio.run(repo.search_transcript_turns(
        user_id="u1", tenant_id="t1", query="NVDA 估值", embedding=None,
        conversation_id=None, limit=5,
    ))
    params = cur.execute.await_args.args[1]
    sql = cur.execute.await_args.args[0]
    assert params["uid"] == "u1" and params["tid"] == "t1"
    assert params["conv"] is None
    assert "t.user_id=%(uid)s AND t.tenant_id=%(tid)s" in sql
    assert "user_id=%(uid)s AND tenant_id=%(tid)s" in sql


def test_lexical_query_splits_chinese_and_codes():
    import asyncio
    from unittest.mock import AsyncMock, MagicMock

    store = MagicMock()
    conn = store._pool.acquire.return_value.__aenter__.return_value
    conn.cursor = MagicMock()
    cur = conn.cursor.return_value.__aenter__.return_value
    cur.fetchall = AsyncMock(return_value=[])
    asyncio.run(MemoryV3Repository(store).search_transcript_turns(
        user_id="u", tenant_id="t", query="NVDA估值为什么高", embedding=None,
    ))
    terms = cur.execute.await_args.args[1]["terms"]
    assert "NVDA" in terms
    assert "估值为什么高" in terms
