import json

import httpx
import pytest

from agent_eval.adapters import api
from agent_eval.answer import judge, reference


def test_judge_sees_followup_context_and_only_cited_material():
    row = dict(answer="本期为35万元[E2-2]", turn=2, question="本期呢？", started_at="2026-01-02",
               previous={"question": "甲公司的年报，金额用万元。", "status": "done"},
               evidence=[dict(seq=1, raw_excerpt="未引的材料"), dict(seq=2, raw_excerpt="本期35万元")])
    data = judge.prepare(row)
    assert data["sources"] == {"E2-2": "本期35万元"}
    assert data["previous_question"] == row["previous"]["question"]
    assert "未引的材料" not in json.dumps(data, ensure_ascii=False)


@pytest.mark.parametrize("answer,flag", [
    (r"\(1,250\text{ 百万美元}\)", "review_semantics"),
    ("**US$4.20/股**", "review_semantics"),
    ("4.20美元/股", "review_semantics"),
    ("4.20港元/股", "missing_value_or_unit"),
    ("4.20美元/股/年", "missing_value_or_unit"),
    ("不是4.20美元/股，实际为3.5美元/股", "value_mismatch"),
    ("旧值为4.20美元/股，**结论：3.5美元/股**", "value_mismatch"),
])
def test_reference_display_units_and_rejected_values(answer, flag):
    target = dict(value=1250, unit="百万美元") if "百万" in answer else dict(value=4.2, unit="美元/股")
    case = dict(question="本期值", targets=[dict(target, tolerance=0)])
    assert reference.screen(case, dict(question="本期值", status="done", answer=answer)) == flag


@pytest.mark.asyncio
async def test_done_is_the_delivered_answer(monkeypatch):
    async def handler(request):
        return httpx.Response(200, text='event: done\ndata: {"message_id":"00000000-0000-0000-0000-000000000001","answer":"公开终稿"}\n\n')
    from agent_eval.adapters import live
    from types import SimpleNamespace
    from contextlib import nullcontext
    factory = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: factory(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(api, "local_agent_db", lambda: nullcontext(SimpleNamespace()))
    async def register(*args):
        pass
    monkeypatch.setattr(api, "register", register)
    def snapshot(conn, row):
        row.update(status="done", answer="内部版本", conversation_id="conv")
        return True
    monkeypatch.setattr(api, "snapshot", snapshot)
    result, = [r async for r in live.chat([{"question": "本期值"}])]
    assert result["answer"] == "公开终稿"
