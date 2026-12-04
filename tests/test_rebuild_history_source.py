# -*- coding: utf-8 -*-
"""无状态上下文装配：只通过内部历史接口取数，失败才回退到 run.history。"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

from agent_service.agents import agentscope_runtime


def _run(history=None):
    return SimpleNamespace(
        tenant_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        conversation_id=uuid.uuid4(),
        request_id=uuid.uuid4(),
        history=list(history or []),
    )


def _runner():
    runner = object.__new__(agentscope_runtime.AgentScopeRunner)
    runner.settings = SimpleNamespace(history_turns=3)
    return runner


def _ctx():
    return SimpleNamespace(budget=SimpleNamespace(expired=lambda: False))


def _texts(messages):
    return [
        ''.join(
            block.text
            for block in message.content
            if getattr(block, 'type', '') == 'text'
        )
        for message in messages
    ]


def test_load_history_context_uses_api_history(monkeypatch):
    turns = [
        {
            'turn': 1,
            'question': '上轮问题',
            'answer': '上轮回答',
        }
    ]
    seen: dict[str, object] = {}

    def fake_load(*args, **kwargs):
        seen['args'] = args
        seen['kwargs'] = kwargs
        return turns

    monkeypatch.setattr(agentscope_runtime, 'load_history_turns', fake_load)

    messages, info = asyncio.run(_runner()._load_history_context(_run(), _ctx()))

    assert info['history_source'] == 'api'
    assert info['recent_turns'] == [1]
    assert _texts(messages) == ['上轮问题', '上轮回答']
    assert seen['kwargs']['settings'] is not None


def test_load_history_context_falls_back_to_run_history_when_api_fails(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError('history service down')

    monkeypatch.setattr(agentscope_runtime, 'load_history_turns', boom)

    messages, info = asyncio.run(
        _runner()._load_history_context(
            _run(
                [
                    {'role': 'user', 'content': '旧问题'},
                    {'role': 'assistant', 'content': '旧回答'},
                ]
            ),
            _ctx(),
        )
    )

    assert info['history_source'] == 'run_history'
    assert _texts(messages) == ['旧问题', '旧回答']


def test_load_history_context_keeps_only_recent_window(monkeypatch):
    turns = [
        {'turn': index, 'question': f'Q{index}', 'answer': f'A{index}'}
        for index in range(1, 9)
    ]

    monkeypatch.setattr(
        agentscope_runtime, 'load_history_turns', lambda *a, **k: turns
    )

    messages, info = asyncio.run(_runner()._load_history_context(_run(), _ctx()))

    # history_turns=3，只回灌最近 3 轮，早期轮次不再生成业务摘要
    assert info['recent_turns'] == [6, 7, 8]
    assert _texts(messages)[0] == 'Q6'
    assert _texts(messages)[-1] == 'A8'
