# -*- coding: utf-8 -*-
"""LLM 语义记忆抽取的解析、校验、来源约束与幂等候选合并。"""
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest

from agent_service.memory import llm_extraction
from agent_service.memory.llm_extraction import (
    ExtractionEvidence,
    ExtractionItem,
    ExtractionResult,
    build_extraction_input,
    merge_drafts,
    parse_extraction,
    run_llm_extraction,
    validate_extraction,
)
from agent_service.memory.memory_items import MemoryItemDraft

TENANT = uuid.UUID("11111111-1111-1111-1111-111111111111")
USER = uuid.UUID("22222222-2222-2222-2222-222222222222")
CONV = uuid.UUID("33333333-3333-3333-3333-333333333333")
RUN = uuid.UUID("44444444-4444-4444-4444-444444444444")
MSG = uuid.UUID("55555555-5555-5555-5555-555555555555")
OLD = uuid.UUID("66666666-6666-6666-6666-666666666666")

QUESTION = "请分析英伟达最新的财报。"
ANSWER = "当前估值偏高，2025年扣非净利润为20亿元。用户要求后续统一使用扣非净利润。"


def _item(**overrides):
    data = dict(
        kind="conclusion",
        content="当前估值偏高",
        action="add",
        supersedes_id=None,
        confidence=0.9,
        importance=0.8,
        reason="研究结论",
        evidence=[ExtractionEvidence(source="assistant_answer", quote="当前估值偏高")],
    )
    data.update(overrides)
    return ExtractionItem(**data)


def _parse(items):
    return ExtractionResult(items=list(items))


def _prompt():
    return build_extraction_input(question=QUESTION, answer=ANSWER)


def _validate(items, **overrides):
    kwargs = dict(
        prompt_text=_prompt(),
        active_items=None,
        run_id=RUN,
        message_id=MSG,
        turn=3,
    )
    kwargs.update(overrides)
    return validate_extraction(_parse(items), **kwargs)


def test_parse_extraction_accepts_plain_and_fenced_json():
    plain = '{"items":[{"kind":"scope","content":"统一使用扣非净利润"}]}'
    fenced = "```json\n" + plain + "\n```"
    assert parse_extraction(plain).items[0].kind == "scope"
    assert parse_extraction(fenced).items[0].content == "统一使用扣非净利润"


def test_parse_extraction_rejects_invalid_json():
    with pytest.raises(ValueError):
        parse_extraction("not json")


def test_parse_extraction_rejects_wrong_schema():
    with pytest.raises(ValueError):
        parse_extraction('{"items": "oops"}')


def test_natural_language_conclusion_without_markdown_is_accepted():
    drafts, ids, info = _validate([_item()])
    assert info["status"] == "ok"
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.kind == "conclusion"
    assert draft.content == "当前估值偏高"
    assert draft.importance == 0.8
    assert draft.source_run_id == RUN
    assert draft.source_message_id == MSG
    assert draft.source_turn == 3
    assert draft.source_ref["prompt_version"] == "v1"
    assert ids == []


def test_user_scope_is_extracted():
    drafts, _, _ = _validate(
        [
            _item(
                kind="scope",
                content="后续分析统一使用扣非净利润",
                evidence=[ExtractionEvidence(source="user_message", quote="统一使用扣非净利润")],
            )
        ]
    )
    assert [draft.kind for draft in drafts] == ["scope"]


def test_fact_requires_evidence():
    drafts, _, info = _validate(
        [_item(kind="fact", content="2025年扣非净利润为20亿元", evidence=[])]
    )
    assert drafts == []
    assert info["rejections"][0]["reason"] == "fact_requires_evidence"


def test_fact_with_supported_evidence_is_accepted():
    drafts, _, _ = _validate(
        [
            _item(
                kind="fact",
                content="2025年扣非净利润为20亿元",
                evidence=[
                    ExtractionEvidence(
                        source="assistant_answer",
                        quote="2025年扣非净利润为20亿元",
                    )
                ],
            )
        ]
    )
    assert [draft.kind for draft in drafts] == ["fact"]


def test_hypothesis_is_accepted():
    drafts, _, _ = _validate(
        [
            _item(
                kind="hypothesis",
                content="未来三年净利润复合增长率预计为10%",
                evidence=[
                    ExtractionEvidence(
                        source="assistant_answer",
                        quote="当前估值偏高",
                    )
                ],
            )
        ]
    )
    assert [draft.kind for draft in drafts] == ["hypothesis"]


def test_empty_result_creates_no_memory():
    drafts, ids, info = _validate([])
    assert drafts == []
    assert ids == []
    assert info["status"] == "empty"


def test_unknown_kind_and_action_are_rejected():
    drafts, _, info = _validate(
        [_item(kind="bogus"), _item(action="explode", content="另一条")]
    )
    assert drafts == []
    reasons = [item["reason"] for item in info["rejections"]]
    assert reasons == ["unknown_kind", "unknown_action"]


def test_supersede_requires_existing_active_item():
    active = [{"id": str(OLD), "kind": "hypothesis", "content": "增长率15%"}]
    drafts, ids, info = _validate(
        [
            _item(
                kind="hypothesis",
                content="未来三年净利润增长率预计为10%",
                action="supersede",
                supersedes_id=str(OLD),
                evidence=[
                    ExtractionEvidence(source="user_message", quote="当前估值偏高")
                ],
            )
        ],
        active_items=active,
    )
    assert info["status"] == "ok"
    assert drafts[0].supersedes_id == OLD
    assert ids == []


def test_supersede_unknown_id_is_rejected():
    drafts, _, info = _validate(
        [_item(action="supersede", supersedes_id=str(OLD))]
    )
    assert drafts == []
    assert info["rejections"][0]["reason"] == "unknown_supersedes_id"


def test_evidence_not_present_in_input_is_rejected():
    drafts, _, info = _validate(
        [
            _item(
                evidence=[
                    ExtractionEvidence(source="assistant_answer", quote="这句话不在输入里")
                ]
            )
        ]
    )
    assert drafts == []
    assert info["rejections"][0]["reason"] == "evidence_not_found"


def test_duplicate_output_entries_are_deduplicated():
    drafts, _, info = _validate([_item(), _item()])
    assert len(drafts) == 1
    assert info["rejections"][0]["reason"] == "duplicate_in_output"


def test_invalidate_action_targets_existing_item():
    active = [{"id": str(OLD), "kind": "conclusion", "content": "旧结论"}]
    drafts, ids, info = _validate(
        [_item(kind="conclusion", action="invalidate", supersedes_id=str(OLD))],
        active_items=active,
    )
    assert drafts == []
    assert ids == [OLD]
    assert info["invalidated"] == 1


def test_max_items_limits_drafts_but_not_invalidations():
    active = [{"id": str(OLD), "kind": "conclusion", "content": "旧结论"}]
    drafts, ids, info = _validate(
        [
            _item(content="结论一"),
            _item(content="结论二"),
            _item(action="invalidate", supersedes_id=str(OLD)),
        ],
        active_items=active,
        max_items=1,
    )
    assert len(drafts) == 1
    assert ids == [OLD]
    assert any(item["reason"] == "max_items" for item in info["rejections"])


class _Client:
    def __init__(self, content="", error=None):
        self.content = content
        self.error = error
        self.calls = []

    def complete(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            content=self.content,
            model="test-model",
            prompt_tokens=12,
            completion_tokens=8,
            reasoning_tokens=0,
            finish_reason="stop",
            attempts=1,
        )


def test_run_llm_extraction_reports_audit_and_drafts():
    client = _Client(
        '{"items":[{"kind":"conclusion","content":"当前估值偏高",'
        '"action":"add","confidence":0.9,"importance":0.7,'
        '"evidence":[{"source":"assistant_answer","quote":"当前估值偏高"}]}]}'
    )
    drafts, ids, info, audit = run_llm_extraction(
        client,
        question=QUESTION,
        answer=ANSWER,
        evidences=[],
        active_items=[],
        run_id=RUN,
        message_id=MSG,
        turn=2,
    )
    assert len(drafts) == 1
    assert info["status"] == "ok"
    assert audit["purpose"] == "memory_extraction"
    assert audit["prompt_tokens"] == 12
    assert client.calls[0][1]["purpose"] == "memory_extraction"


def test_run_llm_extraction_failure_is_non_fatal():
    drafts, ids, info, audit = run_llm_extraction(
        _Client(error=RuntimeError("llm down")),
        question=QUESTION,
        answer=ANSWER,
        evidences=[],
        active_items=[],
        run_id=RUN,
        message_id=MSG,
        turn=2,
    )
    assert drafts == []
    assert ids == []
    assert info["status"] == "error"
    assert audit["status"] == "error"


def test_run_llm_extraction_invalid_json_is_rejected():
    drafts, ids, info, audit = run_llm_extraction(
        _Client(content="not json"),
        question=QUESTION,
        answer=ANSWER,
        evidences=[],
        active_items=[],
        run_id=RUN,
        message_id=MSG,
        turn=2,
    )
    assert drafts == []
    assert ids == []
    assert info["status"] == "invalid"
    assert audit["status"] == "invalid"


def test_merge_drafts_prefers_llm_and_deduplicates_rules():
    llm = [MemoryItemDraft(kind="conclusion", content="当前估值偏高", source_run_id=RUN)]
    rule = [
        MemoryItemDraft(kind="conclusion", content="当前估值偏高", source_run_id=RUN),
        MemoryItemDraft(kind="scope", content="统一使用扣非净利润", source_run_id=RUN),
    ]
    merged = merge_drafts(llm, rule)
    assert len(merged) == 2
    assert merged[0] is llm[0]
    assert merged[1].kind == "scope"


def test_build_extraction_input_includes_active_ids_for_supersede():
    text = build_extraction_input(
        question=QUESTION,
        answer=ANSWER,
        active_items=[{"id": str(OLD), "kind": "hypothesis", "content": "增长率15%"}],
    )
    assert f"id={OLD}" in text
    assert "增长率15%" in text
