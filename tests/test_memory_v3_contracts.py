"""Pure contract tests for V3 extraction and Dreaming parsers."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEM_DIR = ROOT / "services" / "memory-service"
if str(MEM_DIR) not in sys.path:
    sys.path.insert(0, str(MEM_DIR))

from memsvc.v3.extraction import _parse as parse_extraction, _split_full_text  # noqa: E402
from memsvc.v3.dreaming import _parse as parse_dreaming  # noqa: E402


def test_extraction_parser_accepts_json_array_and_code_fence():
    payload = [{"memory_type": "user_profile", "content": "用户偏好长期投资"}]
    assert parse_extraction("```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```") == payload


def test_extraction_parser_rejects_non_array():
    try:
        parse_extraction('{"items": []}')
    except ValueError:
        pass
    else:
        raise AssertionError("expected invalid extraction payload to fail")


def test_dreaming_parser_accepts_structured_output():
    payload = {"fixes": [], "nodes": [{"node_key": "stock:NVDA"}], "edges": []}
    assert parse_dreaming(json.dumps(payload)) == payload


def test_schema_has_no_session_index_and_keeps_l2_append_only():
    """建库脚本就是当前形状：L1 不落表，L2 追加式。"""
    schema = (MEM_DIR / "sql" / "schema.sql").read_text(encoding="utf-8")
    # L1 只在 API Service 的 messages 里，记忆库不保留任何会话索引副本
    assert "CREATE TABLE IF NOT EXISTS transcript_refs" not in schema
    assert "CREATE TABLE IF NOT EXISTS mem_turns" not in schema
    assert "CREATE TABLE IF NOT EXISTS memory_items_v3" in schema
    assert "UNIQUE(user_id, logical_key, version)" in schema
    assert "CREATE TABLE IF NOT EXISTS memory_events_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS knowledge_edges_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS knowledge_events_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS memory_jobs_v3" in schema
    assert "CREATE TABLE IF NOT EXISTS dreaming_cursors_v3" in schema


def test_long_transcript_chunking_is_lossless_with_overlap():
    source = ("用户长期投资偏好。" * 900)
    chunks = _split_full_text(source, max_chars=1000, overlap=100)
    assert len(chunks) > 1
    # Every source character is represented in the ordered overlapping chunks.
    rebuilt = chunks[0]
    for chunk in chunks[1:]:
        overlap = min(100, len(rebuilt), len(chunk))
        while overlap and rebuilt[-overlap:] != chunk[:overlap]:
            overlap -= 1
        rebuilt += chunk[overlap:]
    assert rebuilt == source
