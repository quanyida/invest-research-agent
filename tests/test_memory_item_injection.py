# -*- coding: utf-8 -*-
"""Phase 4d：结构化记忆上下文注入（渲染、预算、系统提示接入）。

只覆盖纯函数与读取封装，不依赖真实 PostgreSQL。
"""
from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from agent_service.agents import agentscope_runtime, context
from agent_service.memory import memory_items
from agent_service.memory.memory_items import render_memory_block


def _item(
    kind=memory_items.KIND_CONCLUSION,
    content="毛利率持续改善",
    status=memory_items.STATUS_ACTIVE,
    dedupe_key=None,
    source_summary_version=None,
):
    return {
        "kind": kind,
        "content": content,
        "status": status,
        "dedupe_key": dedupe_key,
        "source_summary_version": source_summary_version,
    }


def test_render_only_active_items():
    rows = [
        _item(content="有效结论"),
        _item(content="已失效结论", status=memory_items.STATUS_INVALIDATED),
        _item(content="被取代结论", status=memory_items.STATUS_SUPERSEDED),
    ]

    block, stats = render_memory_block(rows)

    assert "有效结论" in block
    assert "已失效结论" not in block
    assert "被取代结论" not in block
    assert stats["active_count"] == 1
    assert stats["injected_count"] == 1
    assert stats["truncated"] is False


def test_render_dedupes_same_key():
    rows = [
        _item(content="毛利率持续改善", dedupe_key="c-1"),
        _item(content="毛利率持续改善（重复）", dedupe_key="c-1"),
    ]

    block, stats = render_memory_block(rows)

    assert block.count("毛利率") == 1
    assert stats["injected_count"] == 1


def test_render_respects_item_budget():
    rows = [_item(content=f"结论{i}", dedupe_key=f"k{i}") for i in range(5)]

    block, stats = render_memory_block(rows, max_items=2)

    assert stats["injected_count"] == 2
    assert stats["truncated"] is True
    assert "结论2" not in block


def test_render_respects_char_budget():
    rows = [
        _item(content="甲" * 40, dedupe_key="a"),
        _item(content="乙" * 40, dedupe_key="b"),
    ]

    block, stats = render_memory_block(rows, max_chars=60)

    assert stats["truncated"] is True
    assert stats["injected_count"] >= 1
    assert len(block) <= 60


def test_render_stops_when_char_budget_exhausted_across_kinds():
    rows = [
        _item(kind=memory_items.KIND_SCOPE, content="甲" * 40, dedupe_key="s"),
        _item(kind=memory_items.KIND_CONCLUSION, content="乙" * 40, dedupe_key="c"),
        _item(kind=memory_items.KIND_HYPOTHESIS, content="丙" * 40, dedupe_key="h"),
    ]

    block, stats = render_memory_block(rows, max_chars=60)

    assert stats["truncated"] is True
    assert stats["injected_count"] == 1
    assert len(block) <= 60
    scope_label = f"- {memory_items.KIND_LABELS[memory_items.KIND_SCOPE]}："
    assert scope_label in block
    # Kinds that did not fit must not leave a bare group label behind.
    assert f"- {memory_items.KIND_LABELS[memory_items.KIND_CONCLUSION]}：" not in block
    assert f"- {memory_items.KIND_LABELS[memory_items.KIND_HYPOTHESIS]}：" not in block


def test_render_empty_when_no_items():
    block, stats = render_memory_block([])

    assert block == ""
    assert stats["injected_count"] == 0
    assert stats["chars"] == 0


def test_render_zero_budget_returns_empty():
    block, stats = render_memory_block([_item()], max_items=0)

    assert block == ""
    assert stats["injected_count"] == 0


def test_render_skips_summary_derived_when_disabled():
    rows = [
        _item(content="来自旧摘要", source_summary_version=3),
        _item(content="来自原始消息", source_summary_version=None),
    ]

    block, stats = render_memory_block(rows, include_summary_derived=False)

    assert "来自旧摘要" not in block
    assert "来自原始消息" in block
    assert stats["skipped_summary_derived"] == 1


def _ctx(**overrides):
    data = {
        "turn": 2,
        "allowed_tools": [],
        "memory_items_block": "",
        "settings": SimpleNamespace(ifind_raw_passthrough=False),
    }
    data.update(overrides)
    return SimpleNamespace(**data)


def test_system_prompt_includes_memory_block():
    prompt = context.build_agent_system_prompt(
        _ctx(memory_items_block="【结构化记忆（仅 ACTIVE，带来源锚点）】\n- 重要结论：\n  - 毛利率改善")
    )

    assert "【结构化记忆】" in prompt
    assert "毛利率改善" in prompt
    assert "以近期原文/新证据为准" in prompt


def test_system_prompt_omits_memory_block_when_empty():
    prompt = context.build_agent_system_prompt(_ctx())

    assert "【结构化记忆】" not in prompt


def test_load_structured_memory_disabled_by_budget():
    settings = SimpleNamespace(memory_items_max_items=0, memory_items_max_chars=1500)

    info = agentscope_runtime._load_structured_memory(
        settings, "t", "u", "c", True
    )

    assert info["status"] == "disabled"
    assert info["injected_count"] == 0


def test_load_structured_memory_unavailable_on_db_error(monkeypatch):
    @contextmanager
    def broken(_tenant_id, _user_id):
        raise RuntimeError("agent db down")
        yield

    monkeypatch.setattr(agentscope_runtime, "agent_tenant_scope", broken)
    settings = SimpleNamespace(memory_items_max_items=10, memory_items_max_chars=1500)

    info = agentscope_runtime._load_structured_memory(
        settings, "t", "u", "c", True
    )

    assert info["status"] == "unavailable"
    assert info["injected_count"] == 0


def test_load_structured_memory_renders_rows(monkeypatch):
    @contextmanager
    def scope(_tenant_id, _user_id):
        yield object()

    rows = [
        _item(content="毛利率持续改善", dedupe_key="gross-margin"),
        _item(content="已失效结论", status=memory_items.STATUS_INVALIDATED),
    ]

    monkeypatch.setattr(agentscope_runtime, "agent_tenant_scope", scope)
    monkeypatch.setattr(
        agentscope_runtime,
        "list_active_items",
        lambda db, conversation_id, *, kinds=None, limit=50: rows,
    )
    settings = SimpleNamespace(memory_items_max_items=10, memory_items_max_chars=1500)

    info = agentscope_runtime._load_structured_memory(
        settings, "t", "u", "c", True
    )

    assert info["status"] == "ok"
    assert info["injected_count"] == 1
    assert "毛利率持续改善" in info["block"]
    assert "已失效结论" not in info["block"]
    assert set(info) >= {
        "status",
        "active_count",
        "injected_count",
        "chars",
        "skipped_summary_derived",
        "truncated",
        "block",
    }
def test_system_prompt_prefers_memory_context_block():
    prompt = context.build_agent_system_prompt(
        _ctx(
            memory_context_block="【会话总览】\n研究对象：新能源",
            memory_items_block="【结构化记忆（仅 ACTIVE）】\n- 旧条目",
        )
    )

    assert "【会话记忆（按当前问题筛选）】" in prompt
    assert "研究对象：新能源" in prompt
    assert "旧条目" not in prompt

def test_system_prompt_falls_back_to_items_block_when_context_empty():
    prompt = context.build_agent_system_prompt(
        _ctx(
            memory_context_block="   ",
            memory_items_block="【结构化记忆（仅 ACTIVE）】\n- 旧条目",
        )
    )

    assert "【结构化记忆】" in prompt
    assert "旧条目" in prompt
    assert "【会话记忆（按当前问题筛选）】" not in prompt
