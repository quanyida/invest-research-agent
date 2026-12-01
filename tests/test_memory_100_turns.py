# -*- coding: utf-8 -*-
"""100 轮投研会话综合测试：分段摘要、总览增量与结构化记忆协同。"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

from agentscope.message import AssistantMsg, UserMsg
from agentscope.state import AgentState

from agent_service.agents.agentscope_runtime import AgentScopeRunner
from agent_service.agents.budget import Budget
from agent_service.memory.agent_state_store import (
    segment_through,
    summary_through,
)
from agent_service.memory.history_context import (
    segment_summary_range,
    summary_body,
    wrap_segment_summary,
)
from agent_service.memory.llm_extraction import (
    ExtractionEvidence,
    ExtractionItem,
    ExtractionResult,
    build_extraction_input,
    validate_extraction,
)
from agent_service.memory.memory_items import dedupe_key, render_memory_block

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
RUN = uuid.UUID("44444444-4444-4444-4444-444444444444")
MESSAGE = uuid.UUID("55555555-5555-5555-5555-555555555555")

MILESTONES = {
    5: "研究口径：统一使用扣非净利润",
    10: "初始假设：毛利率将持续提升",
    20: "关键事实：2025年扣非净利润为20亿元",
    30: "阶段结论：当前估值合理",
    50: "假设修正：毛利率不会持续提升，原假设被推翻",
    60: "估值预测：目标价下调至120元",
    80: "新增风险：供应链集中度过高",
    100: "用户追问：最初研究假设是什么，后来如何变化",
}


def _runner(**overrides: object) -> AgentScopeRunner:
    runner = object.__new__(AgentScopeRunner)
    values = {
        "history_turns": 2,
        "memory_segments_enabled": True,
        "memory_segment_turns": 10,
        "memory_segment_max_chars": 6000,
        "memory_overview_max_chars": 20000,
        "memory_segment_timeout_seconds": 45.0,
        "memory_overview_timeout_seconds": 45.0,
        "llm_model": "test-model",
        "agent_state_save": True,
    }
    values.update(overrides)
    runner.settings = SimpleNamespace(**values)
    return runner


def _ctx(turn: int) -> SimpleNamespace:
    return SimpleNamespace(
        turn=turn,
        budget=Budget(timeout_seconds=600, max_tools=0, max_models=5000),
    )


def _run(turn: int) -> SimpleNamespace:
    return SimpleNamespace(
        question=_question(turn),
        conversation_id=CONV,
        run_id=RUN,
        message_id=MESSAGE,
    )


def _question(turn: int) -> str:
    marker = MILESTONES.get(turn)
    return f"第{turn}轮问题：" + (marker or "常规讨论")


def _answer(turn: int) -> str:
    marker = MILESTONES.get(turn)
    return f"第{turn}轮回答：" + (marker or "常规更新")


def _audit(start: int, end: int) -> dict[str, object]:
    return {
        "kind": "llm",
        "purpose": "memory_segment_summary",
        "calls": 1,
        "prompt_tokens": 20,
        "completion_tokens": 10,
        "covered_turns": list(range(start, end + 1)),
        "failed_turns": [],
        "complete": True,
    }


def _message_text(message) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    return "".join(
        str(getattr(block, "text", "")) for block in (content or [])
    )


class _OverviewModel:
    """模拟增量合并：保留已有总览，再追加本阶段内容。"""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    async def __call__(self, messages):
        text = _message_text(messages[1])
        self.prompts.append(text)
        old = ""
        new = ""
        old_marker = "【已有会话总览】\n"
        new_marker = "【新增阶段摘要】\n"
        if old_marker in text:
            rest = text.split(old_marker, 1)[1]
            if new_marker in rest:
                old, new = rest.split(new_marker, 1)
            else:
                old = rest
        elif new_marker in text:
            new = text.split(new_marker, 1)[1]
        body = "\n".join(part.strip() for part in (old, new) if part.strip())
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=body)],
            usage=SimpleNamespace(input_tokens=50, output_tokens=20),
            finished_reason="completed",
        )


class _MemoryStore:
    """最小内存存储，模拟 upsert + supersede 只做状态流转。"""

    def __init__(self) -> None:
        self.rows: dict[str, SimpleNamespace] = {}

    def active(self) -> list[dict[str, object]]:
        return [
            {
                "id": str(row.id),
                "kind": row.kind,
                "content": row.content,
                "status": row.status,
            }
            for row in self.rows.values()
            if row.status == "ACTIVE"
        ]

    def apply(self, drafts, invalidate_ids) -> None:
        for draft in drafts:
            key = dedupe_key(draft.kind, draft.content)
            row = self.rows.get(key)
            if row is None:
                row = SimpleNamespace(
                    id=uuid.uuid4(),
                    kind=draft.kind,
                    content=draft.content,
                    status="ACTIVE",
                    importance=draft.importance,
                    reason="",
                    turn=draft.source_turn,
                )
                self.rows[key] = row
            elif draft.importance is not None:
                row.importance = draft.importance
            reason = (draft.source_ref or {}).get("reason")
            if reason:
                row.reason = reason
            if draft.supersedes_id is not None:
                for old in self.rows.values():
                    if old.id == draft.supersedes_id:
                        old.status = "SUPERSEDED"
        for item_id in invalidate_ids:
            for old in self.rows.values():
                if old.id == item_id:
                    old.status = "INVALIDATED"

    def find(self, kind: str, content: str) -> SimpleNamespace:
        return self.rows[dedupe_key(kind, content)]


def _extraction_items(turn: int, store: _MemoryStore) -> list[ExtractionItem]:
    if turn == 5:
        return [
            ExtractionItem(
                kind="scope",
                content="统一使用扣非净利润",
                confidence=0.95,
                importance=0.95,
                reason="用户明确研究口径",
            )
        ]
    if turn == 10:
        return [
            ExtractionItem(
                kind="hypothesis",
                content="毛利率将持续提升",
                confidence=0.9,
                importance=0.9,
                reason="初始研究假设",
            )
        ]
    if turn == 20:
        return [
            ExtractionItem(
                kind="fact",
                content="2025年扣非净利润为20亿元",
                confidence=0.98,
                importance=0.9,
                reason="财报关键数据",
                evidence=[ExtractionEvidence(source="财报", quote="扣非净利润为20亿元")],
            )
        ]
    if turn == 30:
        return [
            ExtractionItem(
                kind="conclusion",
                content="当前估值合理",
                confidence=0.85,
                importance=0.8,
                reason="阶段性结论",
            )
        ]
    if turn == 50:
        old = store.find("hypothesis", "毛利率将持续提升")
        return [
            ExtractionItem(
                kind="hypothesis",
                content="毛利率不会持续提升",
                action="supersede",
                supersedes_id=str(old.id),
                confidence=0.9,
                importance=0.95,
                reason="新数据推翻原假设",
            )
        ]
    if turn == 60:
        old = store.find("conclusion", "当前估值合理")
        return [
            ExtractionItem(
                kind="conclusion",
                content="目标价下调至120元",
                action="update",
                supersedes_id=str(old.id),
                confidence=0.85,
                importance=0.9,
                reason="估值预测调整",
            )
        ]
    if turn == 80:
        return [
            ExtractionItem(
                kind="hypothesis",
                content="供应链集中度过高构成风险",
                confidence=0.8,
                importance=0.85,
                reason="新增风险判断",
            )
        ]
    if turn == 100:
        return [
            ExtractionItem(
                kind="open_question",
                content="最初假设及变化原因待复盘",
                confidence=0.7,
                importance=0.6,
                reason="用户追问历史假设",
            )
        ]
    return []


def test_100_turn_conversation_keeps_segments_overview_and_memory():
    runner = _runner()
    state = AgentState()
    agent = SimpleNamespace(state=state)
    overview_model = _OverviewModel()
    runner._model = lambda **_kwargs: overview_model

    async def fake_segment(turns, _ctx, *, start_turn, end_turn, prior_tail=""):
        body = "\n".join(
            f"第{item['turn']}轮：{item['question']} / {item['answer']}"
            for item in turns
        )
        return (
            wrap_segment_summary(body, start_turn, end_turn),
            _audit(start_turn, end_turn),
        )

    runner._summarize_segment = fake_segment
    store = _MemoryStore()
    segments = []

    for turn in range(1, 101):
        state.context.append(
            UserMsg(name="user", content=_question(turn), metadata={"turn": turn})
        )
        state.context.append(
            AssistantMsg(
                name="assistant",
                content=_answer(turn),
                metadata={"turn": turn},
            )
        )
        new_segments, _info, _audits = asyncio.run(
            runner._roll_segments(
                _run(turn),
                _ctx(turn),
                agent,
                answer=_answer(turn),
                include_current=True,
            )
        )
        if new_segments:
            segments.extend(new_segments)
            asyncio.run(
                runner._refresh_overview(
                    _run(turn),
                    _ctx(turn),
                    agent,
                    new_segments=new_segments,
                )
            )
        items = _extraction_items(turn, store)
        if items:
            question = _question(turn)
            answer = _answer(turn)
            evidences = (
                [{"tool": "财报", "raw_excerpt": "扣非净利润为20亿元"}]
                if turn == 20
                else []
            )
            prompt_text = build_extraction_input(
                question=question,
                answer=answer,
                evidences=evidences,
                active_items=store.active(),
            )
            drafts, invalidate_ids, info = validate_extraction(
                ExtractionResult(items=items),
                prompt_text=prompt_text,
                active_items=store.active(),
                run_id=RUN,
                message_id=MESSAGE,
                turn=turn,
            )
            assert info["accepted"] == len(items)
            store.apply(drafts, invalidate_ids)

    # 1. 100 轮形成 10 个连续阶段，每段 10 轮，范围可独立识别。
    assert len(segments) == 10
    assert [item.segment_index for item in segments] == list(range(1, 11))
    assert [
        segment_summary_range(item.summary) for item in segments
    ] == [(1, 10), (11, 20), (21, 30), (31, 40), (41, 50),
          (51, 60), (61, 70), (71, 80), (81, 90), (91, 100)]
    assert segment_through(state) == 100

    # 2. 早期研究口径与关键事实保留在对应阶段摘要里。
    assert "统一使用扣非净利润" in segments[0].summary
    assert "2025年扣非净利润为20亿元" in segments[1].summary
    assert "原假设被推翻" in segments[4].summary
    assert "目标价下调至120元" in segments[5].summary
    assert "供应链集中度过高" in segments[7].summary

    # 3. 总览增量更新且保留全部关键里程碑与变化原因。
    overview = summary_body(state.summary)
    for phrase in (
        "统一使用扣非净利润",
        "2025年扣非净利润为20亿元",
        "当前估值合理",
        "原假设被推翻",
        "目标价下调至120元",
        "供应链集中度过高",
        "最初研究假设",
    ):
        assert phrase in overview
    assert summary_through(state) == 100
    assert len(overview_model.prompts) == 10
    assert all("【已有会话总览】" in prompt for prompt in overview_model.prompts[1:])

    # 4. 历史假设与当前假设可区分：旧假设只做状态流转，不删除。
    old_hypothesis = store.find("hypothesis", "毛利率将持续提升")
    current_hypothesis = store.find("hypothesis", "毛利率不会持续提升")
    assert old_hypothesis.status == "SUPERSEDED"
    assert current_hypothesis.status == "ACTIVE"
    assert old_hypothesis.content != current_hypothesis.content

    # 5. 结论变化原因可追溯。
    new_conclusion = store.find("conclusion", "目标价下调至120元")
    assert new_conclusion.reason == "估值预测调整"
    assert store.find("conclusion", "当前估值合理").status == "SUPERSEDED"

    # 6. 结构化记忆没有被多次摘要清理，且注入时排除已失效条目。
    block, stats = render_memory_block(store.active() + [
        {
            "id": str(row.id),
            "kind": row.kind,
            "content": row.content,
            "status": row.status,
            "importance": row.importance,
        }
        for row in store.rows.values()
        if row.status != "ACTIVE"
    ], max_chars=4000)
    assert "统一使用扣非净利润" in block
    assert "2025年扣非净利润为20亿元" in block
    assert "毛利率不会持续提升" in block
    assert "毛利率将持续提升" not in block
    assert "当前估值合理" not in block
    assert stats["truncated"] is False

    # 7. 每轮上下文规模可控：只保留最近若干轮原文。
    assert len(state.context) <= (10 + 2) * 2
