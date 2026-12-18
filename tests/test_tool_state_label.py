"""框架内置工具状态归一到前端约定的测试。

背景：审计链工具（AuditedTool）的 status 是 ok/error，而框架内置工具（Skill、
ConversationRead）走 ToolResultState（success/error/...）。前端只认 ok，若把
success 原样下发，内置工具成功会被错误显示成"取数失败"。_state_label 负责
把两者统一到 ok/error/running 口径。
"""
from __future__ import annotations

from agentscope.event import ToolResultEndEvent
from agentscope.message import ToolResultState

from agent_service.agents.evidence_collector import EvidenceCollector
from agent_service.domain.events import EventBridge, _state_label


def test_success_maps_to_ok() -> None:
    assert _state_label(ToolResultState.SUCCESS) == "ok"
    # 也接受枚举的字符串/枚举实例两种传入形式
    assert _state_label("success") == "ok"


def test_error_states_unchanged() -> None:
    assert _state_label(ToolResultState.ERROR) == "error"
    assert _state_label(ToolResultState.INTERRUPTED) == "interrupted"
    assert _state_label(ToolResultState.DENIED) == "denied"


def test_running_unchanged() -> None:
    assert _state_label(ToolResultState.RUNNING) == "running"


def test_unknown_state_is_lowercased_string() -> None:
    assert _state_label("WAT") == "wat"


def test_builtin_tool_success_emits_ok_in_tool_end() -> None:
    """回归截图问题：框架内置工具（Skill）成功时 tool_end 必须是 ok 而非 success。"""
    bridge = EventBridge(EvidenceCollector(turn=1), budget=None)
    # 无 collector 记录时走 _state_label 分支（框架内置工具路径）
    event = ToolResultEndEvent(
        reply_id="reply-1",
        tool_call_id="call-1",
        state=ToolResultState.SUCCESS,
    )
    out = bridge.handle(event)
    tool_end = [data for name, data in out if name == "tool_end"]
    assert tool_end, "应产生 tool_end 事件"
    assert tool_end[-1]["status"] == "ok", (
        f"框架内置工具成功必须归一为 ok，实际 {tool_end[-1]['status']!r}"
    )
