# -*- coding: utf-8 -*-
"""记忆重建只通过内部历史接口取数，失败才回退到 run.history。"""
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
    runner.settings = SimpleNamespace(history_turns=3, agent_state_save=True)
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


def test_rebuild_state_uses_api_history(monkeypatch):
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

    summary, messages, info = asyncio.run(
        _runner()._rebuild_state(_run(), _ctx(), [])
    )

    assert summary == ''
    assert info['history_source'] == 'api'
    assert _texts(messages) == ['上轮问题', '上轮回答']
    assert seen['kwargs']['settings'] is not None


def test_rebuild_state_falls_back_to_run_history_when_api_fails(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError('history service down')

    monkeypatch.setattr(agentscope_runtime, 'load_history_turns', boom)

    summary, messages, info = asyncio.run(
        _runner()._rebuild_state(
            _run(
                [
                    {'role': 'user', 'content': '旧问题'},
                    {'role': 'assistant', 'content': '旧回答'},
                ]
            ),
            _ctx(),
            [],
        )
    )

    assert summary == ''
    assert info['history_source'] == 'run_history'
    assert _texts(messages) == ['旧问题', '旧回答']