import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

from api_service.domain.message_status import apply_run_result, reset_for_retry
from agent_service.domain.research_progress import ResearchProgress, interrupted


def run(kind="research"):
    return SimpleNamespace(run_id=uuid4(), message_id=uuid4(), request_id=uuid4(),
                           run_type=kind, question="核对指数行情和成交额")


def record(seq, name, symbol="", *, ref=None, error=None, rows=None, offset=-2):
    evidence = {"id": ref, "raw_text": json.dumps({"rows": rows or []})} if ref else None
    return SimpleNamespace(seq=seq, tool="mcp__aktools__get_data",
                           args={"name": name, "params": {"symbol": symbol}, "offset": offset},
                           evidence=evidence, status="error" if error else "ok", error_code=error)


def feed(progress, rows, call_id="1"):
    progress.observe("tool_start", {"tool": "mcp__aktools__get_data", "tool_call_id": call_id}, [])
    progress.observe("tool_end", {}, rows)
    progress.tool_finished(call_id)


def test_dynamic_stages_reference_actual_data_and_keep_failures_separate():
    p = ResearchProgress(run())
    p.start()
    initial = p.changed()
    assert [s["stage_id"] for s in initial["stages"]] == ["scope"]
    assert p.changed() is None
    first = record(1, "index_zh_daily_sina", "sh000001", ref="E1-1",
                   rows=[{"date": "2026-12-25", "close": 3557.737}])
    second = record(2, "index_zh_daily_sina", "sz399001", ref="E1-2",
                    rows=[{"date": "2026-12-25", "close": 10310.053}])
    failure = record(3, "stock_sector_fund_flow_rank_em", error="AKTOOLS_MCP_ERROR")
    p.observe("tool_start", {"tool": first.tool, "tool_call_id": "a"}, [])
    assert p.changed()["stages"][-1]["stage_status"] == "running"
    p.observe("tool_end", {}, [first])
    p.tool_finished("a")
    assert p.changed()["stages"][-1]["stage_status"] == "completed"
    feed(p, [first, second, failure], "b")
    p.checking()
    assert p.changed()["stages"][-1]["stage_id"] == "verify"
    done = p.finish("回答 [E1-1][E1-2]", {"passed": True, "answer_quality": "normal"})
    assert done["task_status"] == "completed"
    assert done["answer_status"] == "generated"
    assert done["data_status"] == "partial"
    collection = done["stages"][1]
    assert collection["stage_status"] == "partial"
    assert collection["evidence_refs"] == ["E1-1", "E1-2"]
    assert "3557.737" in collection["findings"][0]["description"]
    assert [m["title"] for m in collection["missing_items"]] == ["板块资金流向"]
    assert "东" in collection["missing_items"][0]["description"]
    assert collection["started_at"] and collection["completed_at"]
    assert "mcp__" not in json.dumps(done,ensure_ascii=False)
    assert len(initial["stages"]) == 1


def test_simple_chat_hidden_and_failed_lookup_can_still_generate_answer():
    p = ResearchProgress(run("chat"))
    p.start()
    assert p.changed() is None
    assert p.finish("不需要取数", {"passed": True}) is None
    failure = record(1, "index_zh_daily_sina", "sh000001", error="TOOL_TIMEOUT")
    feed(p, [failure])
    done = p.finish("未能获得收盘价", {"passed": False})
    assert done["data_status"] == "unavailable"
    assert done["task_status"] == "completed"
    assert done["answer_status"] == "generated"
    assert done["stages"][0]["stage_status"] == "failed"


def test_alternative_source_only_resolves_comparable_dataset():
    p = ResearchProgress(run())
    fail = record(1, "index_zh_daily_sina", "sh000001", error="TOOL_TIMEOUT")
    another_period = record(2, "stock_zh_index_daily_tx", "sh000001", ref="E1-2", offset=-6)
    feed(p, [fail, another_period])
    assert p.snapshot()["stages"][0]["missing_items"]
    alternate = record(3, "stock_zh_index_daily_tx", "sh000001", ref="E1-3")
    feed(p, [alternate], "b")
    stage = p.snapshot()["stages"][0]
    assert stage["missing_items"] == []
    assert "新浪财经" in stage["activity"][0]["description"]
    assert "腾讯财经" in stage["activity"][0]["description"]


def test_interruption_checkpoints_and_message_retry_do_not_mix_runs():
    a = run()
    p = ResearchProgress(a)
    p.start()
    p.observe("tool_start", {"tool":"read_file","tool_call_id":"x"}, [])
    stopped = interrupted(p.snapshot(), "cancelled")
    assert stopped["answer_status"] == "not_generated"
    assert stopped["data_status"] == "unavailable"
    assert stopped["task_status"] == "cancelled"
    assert stopped["stages"][-1]["stage_status"] == "skipped"
    assert p.snapshot()["stages"][-1]["stage_status"] == "running"
    b = run()
    b.message_id = a.message_id
    now = datetime.now(timezone.utc)
    row = SimpleNamespace(status="running", request_id=a.request_id, meta={}, content="")
    result_a = SimpleNamespace(status="cancelled", request_id=a.request_id, run_type="research", turn=1,
                               meta={"research_progress": stopped}, error={"code":"USER_CANCELLED"})
    assert apply_run_result(row, result_a, now)
    assert row.meta["research_progress"]["request_id"] == str(a.request_id)
    assert reset_for_retry(row, b.request_id, now)
    assert "research_progress" not in row.meta
    assert not apply_run_result(row, result_a, now)
    assert ResearchProgress(b).snapshot()["stages"] == []


def test_scope_of_document_and_skipped_catalog():
    p = ResearchProgress(run("chat"))
    p.observe("tool_start", {"tool":"mcp__aktools__describe_interface","tool_call_id":"catalog"}, [])
    assert p.changed() is None
    p.observe("tool_start", {"tool":"read_file","tool_call_id":"f"}, [])
    e = SimpleNamespace(seq=1, tool="read_file", args={"file_id":"f"}, evidence={"id":"E1-3"},
                        status="ok", error_code=None)
    p.observe("tool_end", {}, [e])
    p.tool_finished("f")
    done = p.finish("见第 67 页 [E1-3]", {"passed": True})
    assert done["data_status"] == "complete"
    assert done["stages"][0]["stage_id"] == "document"
    assert done["stages"][0]["evidence_refs"] == ["E1-3"]
