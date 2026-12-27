"""会话历史窗口：把 DB 消息行整理成轮次，并转成 AgentScope 消息。

上下文已改为无状态：每轮只回灌最近 N 轮，更早的轮次交给框架自己的压缩。
这里只保留窗口所需的四个纯函数，不再有任何摘要/分段/话题逻辑。
"""
from __future__ import annotations

from typing import Any

from agent_service.agents.verify import strip_citations


def group_history(
    rows: list[dict[str, Any]],
    max_turns: int | None = None,
) -> list[dict[str, Any]]:
    """Pair user questions with the following assistant answer.

    By default every completed turn is returned. Callers that need a bounded
    window must pass ``max_turns`` explicitly so history is never dropped by a
    hidden default.
    """
    by_turn: dict[int, dict[str, Any]] = {}
    pending = ""
    pending_id = ""
    pending_request_id = ""
    fallback = 0
    for row in rows:
        role = str(row.get("role") or "")
        content = str(row.get("content") or "")
        if role == "user":
            pending = content
            pending_id = str(row.get("message_id") or "")
            pending_request_id = str(row.get("request_id") or "")
            continue
        if role != "assistant":
            continue
        if str(row.get("status") or "") != "done" or not content.strip():
            pending = ""
            pending_id = ""
            pending_request_id = ""
            continue
        meta = row.get("meta") if isinstance(row.get("meta"), dict) else {}
        try:
            turn = int(meta.get("turn"))
        except (TypeError, ValueError):
            fallback += 1
            turn = fallback
        fallback = max(fallback, turn)
        by_turn[turn] = {
            "turn": turn,
            "question": pending,
            "answer": content,
            "message_id": str(row.get("message_id") or ""),
            # 会话块要把一轮的两条消息都记下来，否则"我当时怎么问的"取不回原文
            "user_message_id": pending_id,
            # 块批次的边界：from_request 用它，缺了会退化成 conversation_id
            # 导致同会话所有块的唯一键撞车
            "request_id": pending_request_id or str(row.get("request_id") or ""),
            "created_at": row.get("created_at"),
        }
        pending = ""
        pending_id = ""
        pending_request_id = ""
    turns = [by_turn[key] for key in sorted(by_turn)]
    if max_turns is None:
        return turns
    return turns[-max(1, int(max_turns)):]


def turns_from_history(history: list[dict[str, str]] | None) -> list[dict[str, Any]]:
    """Fallback when the database history is unavailable."""
    turns: list[dict[str, Any]] = []
    pending = ""
    for item in history or []:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "")
        if role == "user":
            pending = content
        elif role == "assistant" and content.strip():
            turns.append(
                {
                    "turn": len(turns) + 1,
                    "question": pending,
                    "answer": content,
                }
            )
            pending = ""
    return turns


def split_history(
    turns: list[dict[str, Any]],
    recent_turns: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    size = max(1, int(recent_turns))
    if len(turns) <= size:
        return [], list(turns)
    return list(turns[:-size]), list(turns[-size:])


def turns_to_messages(turns: list[dict[str, Any]]) -> list[Any]:
    from agentscope.message import AssistantMsg, UserMsg

    messages: list[Any] = []
    for item in turns:
        question = str(item.get("question") or "").strip()
        answer = strip_citations(str(item.get("answer") or "")).strip()
        metadata = {"turn": int(item["turn"]), "api_source_time": item.get("created_at")}
        if question:
            messages.append(UserMsg(name="user", content=question, metadata={
                **metadata, "api_source_id": item.get("user_message_id"),
            }))
        if answer:
            messages.append(
                AssistantMsg(name="assistant", content=answer, metadata={
                    **metadata, "api_source_id": item.get("message_id"),
                })
            )
    return messages
