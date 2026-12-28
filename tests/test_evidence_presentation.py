import json
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent_service.agents.answer_guard import guard_answer
from agent_service.agents.evidence_collector import EvidenceCollector, public_evidence_payload
from agent_service.infrastructure.events.persist import _evidence_row
from agent_service.tools.mcp.middleware import MCPGovernance
from api_service.api.routes.conversations import _evidence_payload
from packages.source_meta.presentation import structured_presentation


@pytest.mark.parametrize(("raw", "labels", "rows"), [
    ('[{"日期":"2026-12-28","收盘":10.1200,"代码":"000001","空":null,"大整数":9007199254740993}]',
     ["日期", "收盘", "代码", "空", "大整数"], [["2026-12-28", "10.1200", "000001", None, "9007199254740993"]]),
    ('{"columns":["日期","收盘"],"data":[["2026-12-28",3942.00],["2026-12-29",null]]}',
     ["日期", "收盘"], [["2026-12-28", "3942.00"], ["2026-12-29", None]]),
    ('{"营业收入":"120亿元","归母净利润":"20亿元","报告期":"2025年度"}',
     ["字段", "值"], [["营业收入", "120亿元"], ["归母净利润", "20亿元"], ["报告期", "2025年度"]]),
    ('[]', [], []),
    ('{}', ["字段", "值"], []),
    ('{"columns":["a"],"rows":[{"a":true},{"b":false}],"total_rows":9,"truncated":true}',
     ["a", "b"], [["true", None], [None, "false"]]),
])
def test_table_shapes(raw, labels, rows):
    p = structured_presentation(raw)
    assert p["type"] == "table"
    assert [v["label"] for v in p["columns"]] == labels
    assert p["rows"] == rows and p["displayed_rows"] == len(rows)


def test_nested_and_plain_text_fallback_keep_exact_values():
    p = structured_presentation('{"nested":{"x":[["00001",2.0000],null],"flag":true}}')
    assert p["type"] == "json" and "2.0000" in p["json"]
    assert json.loads(p["json"])["nested"]["x"][0][0] == "00001"
    assert structured_presentation("年报摘录正文") is None
    assert public_evidence_payload({"raw_text": "原文"})["presentation"]["type"] == "text"
    assert public_evidence_payload({"source_url": "https://example.com/", "raw_excerpt": "摘要"})["presentation"]["type"] == "article"
    assert public_evidence_payload({"source_url": "https://example.com/r.pdf#page=10",
                                    "file_location": {"page": 10}})["presentation"]["type"] == "document"


def collect(raw, *, limit):
    c = EvidenceCollector(1, uuid4(), source_scope=("tenant","user","conversation"))
    gov = MCPGovernance(SimpleNamespace(collector=c))
    policy = {"server": "aktools", "tool": "get_data", "result_policy": "aktools"}
    return c, gov._result("mcp__aktools__get_data", policy, {"name": "demo"},
                          raw, limit, time.monotonic())


def test_native_envelope_uses_full_rows_and_same_presentation_live_and_after_reload():
    raw = json.dumps({"name":"demo", "columns":["报告期","字段"], "total_rows":99,
                      "returned_rows":40, "truncated":True,
                      "rows":[{"报告期": f"2025-{i:02}", "字段":"数据" * 30} for i in range(40)]},
                     ensure_ascii=False)
    c, chunk = collect(raw, limit=1300)
    ev, = c.public_evidences()
    assert ev["raw_text"] == raw[:1300]
    assert len(chunk.content[0].text) <= 1300
    live = public_evidence_payload(ev)
    row = _evidence_row(uuid4(), uuid4(), uuid4(), ev)
    history = _evidence_payload(row, 1)
    assert row.raw_excerpt == ev["raw_text"]
    assert row.payload["source_raw_json"] == raw
    assert "source_raw_json" not in live and "source_raw_json" not in history
    assert len(live["raw_excerpt"]) <= 1200 and "raw_text" not in live
    p = live["presentation"]
    assert history["presentation"] == p
    assert p["rows"][-1][0] == "2025-19"
    assert (p["displayed_rows"], p["returned_rows"], p["total_rows"], p["truncated"]) == (20, 40, 99, True)
    assert p["provider"] == "AKShare" and p["interface"] == "demo" and p["fetched_at"]
    assert history["citation_id"] == ev["id"] == "E1-1" and history["source_id"] == ev["source_id"]
    assert guard_answer("营业情况见原始数据[E1-1]。", [ev]).claims[0].verification_status == "linked"


def test_preview_failure_has_no_effect_on_evidence(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError("unexpected format")
    monkeypatch.setattr("agent_service.tools.mcp.middleware.structured_presentation", fail)
    raw = '{"name":"demo","rows":[{"close":1}]}'
    c, chunk = collect(raw, limit=1300)
    ev, = c.public_evidences()
    assert c.audits()[0]["status"] == "ok"
    assert ev["raw_text"] == ev["source_raw_json"] == raw and ev["id"] == "E1-1"
    assert "presentation" not in public_evidence_payload(ev)


def test_bounded_large_cells_dont_truncate_numeric_tokens_inside_table():
    raw = '[' + ','.join('{"n":9007199254740993,"value":"' + "a" * 4000 + '"}' for _ in range(30)) + ']'
    p = structured_presentation(raw)
    assert p["type"] == "table" and p["truncated"]
    assert 0 < p["displayed_rows"] < 20 and p["total_rows"] == 30
    assert all(value == "9007199254740993" and len(other) == 4000 for value, other in p["rows"])
    assert len(json.dumps(p, ensure_ascii=False).encode()) < 24000
