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


def test_v3_schema_keeps_l1_as_references_and_l2_append_only():
    schema = (MEM_DIR / "sql" / "migrations" / "003_memory_v3.sql").read_text(encoding="utf-8")
    assert "CREATE TABLE IF NOT EXISTS transcript_refs" in schema
    assert "user_message_id uuid" in schema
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
